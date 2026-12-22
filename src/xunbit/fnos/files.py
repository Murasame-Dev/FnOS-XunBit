from __future__ import annotations

import re
from typing import Any

from xunbit.fnos.client import FnosClient, FnosError
from xunbit.mapping import join_path, normalize_path

VOL_ROOT_RE = re.compile(r"^/vol\d+$")


class FnosFiles:
    def __init__(self, fnos: FnosClient) -> None:
        self.fnos = fnos

    async def listdir(self, path: str) -> list[dict[str, Any]]:
        packets = await self.fnos.request_all("file.ls", {"path": normalize_path(path)})
        files: list[dict[str, Any]] = []
        for packet in packets:
            files.extend(item for item in (packet.get("files") or []) if isinstance(item, dict))
        return files

    async def names(self, path: str) -> set[str]:
        return {str(item.get("name") or "") for item in await self.listdir(path) if item.get("name")}

    async def exists(self, path: str) -> bool:
        current = normalize_path(path)
        if not current or current == "/" or VOL_ROOT_RE.fullmatch(current):
            return True
        parent, name = current.rsplit("/", 1)
        parent = parent or "/"
        try:
            return name in await self.names(parent)
        except FnosError:
            return False

    async def is_dir(self, path: str) -> bool:
        current = normalize_path(path)
        if not current or current == "/" or VOL_ROOT_RE.fullmatch(current):
            return True
        parent, name = current.rsplit("/", 1)
        parent = parent or "/"
        try:
            for item in await self.listdir(parent):
                if item.get("name") == name:
                    return bool(item.get("dir"))
        except FnosError:
            return False
        return False

    async def ensure_dir(self, path: str) -> None:
        current = normalize_path(path)
        if not current or current == "/" or VOL_ROOT_RE.fullmatch(current):
            return
        if await self.exists(current):
            return
        parent = current.rsplit("/", 1)[0] or "/"
        if parent != current:
            await self.ensure_dir(parent)
        try:
            await self.fnos.request("file.mkdir", {"path": current})
        except FnosError:
            if not await self.exists(current):
                raise

    async def move(self, src: str, dest_dir: str, overwrite: int = 1) -> None:
        source = normalize_path(src)
        target = normalize_path(dest_dir)
        name = source.rsplit("/", 1)[-1]
        dest = join_path(target, name)
        if await self.exists(dest) and not await self.exists(source):
            return
        await self.ensure_dir(target)
        await self.fnos.request(
            "file.mv",
            {"files": [source], "pathTo": target, "overwrite": overwrite},
            timeout=600,
        )

    async def rename(self, path: str, new_name: str) -> None:
        current = normalize_path(path)
        name = (new_name or "").strip().strip("/")
        if not current or not name or "/" in name:
            return
        if current.rsplit("/", 1)[-1] == name:
            return
        await self.fnos.request("file.rename", {"path": current, "newName": name})

    async def remove(self, path: str) -> None:
        current = normalize_path(path)
        if not current or current == "/":
            return
        if not await self.exists(current):
            return
        await self.fnos.request("file.rm", {"files": [current]}, timeout=600)
