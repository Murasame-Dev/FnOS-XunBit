from __future__ import annotations

import json
import re
from typing import Any
from urllib.parse import quote, urlencode

import httpx

from xunbit.eventlog import error as log_error
from xunbit.eventlog import info as log_info
from xunbit.fnos.client import FnosClient, FnosError
from xunbit.mapping import parse_traffic

UIAUTH_RE = re.compile(r'function uiauth\(value\)\{\s*return\s*"([^"]+)"')
CGI_CANDIDATES = (
    "/cgi/ThirdParty/xunlei/index.cgi",
    "/cgi/ThirdParty/Xunlei/index.cgi",
)


class XunleiError(RuntimeError):
    pass


class XunleiClient:
    def __init__(self, fnos: FnosClient) -> None:
        self.fnos = fnos
        self.cgi_base = ""
        self.pan_auth = ""
        self.target = ""
        self.device_name = ""
        self.download_roots: list[dict[str, Any]] = []
        self._http = httpx.AsyncClient(timeout=40.0, follow_redirects=True)

    async def aclose(self) -> None:
        await self._http.aclose()

    async def ensure_ready(self) -> None:
        token = await self.fnos.ensure_login()
        if not self.cgi_base:
            await self._detect_cgi(token)
        if not self.pan_auth:
            await self._refresh_pan_auth(token)
        if not self.target:
            await self._resolve_target()

    async def refresh(self) -> None:
        token = await self.fnos.relogin()
        self.pan_auth = ""
        self.target = ""
        await self._detect_cgi(token)
        await self._refresh_pan_auth(token)
        await self._resolve_target()

    async def parse_url(self, url: str) -> dict[str, Any]:
        data = await self._post("/drive/v1/resource/list", {"urls": url, "page_size": 2000})
        resources = ((data.get("list") or {}).get("resources")) or []
        if not resources:
            raise XunleiError("迅雷未能解析该链接")
        first = resources[0]
        directory = first.get("dir") or {}
        token = directory.get("next_page_token")
        list_id = data.get("list_id") or ""
        while token and list_id:
            page = await self._get(f"/drive/v1/resource/list/{list_id}", {"page_token": token})
            extra = ((page.get("list") or {}).get("resources")) or []
            directory["resources"] = (directory.get("resources") or []) + extra
            token = ((page.get("list") or {}).get("next_page_token")) or ""
        return {"list_id": list_id, "resources": resources}

    def flatten_files(self, resources: list[dict[str, Any]]) -> list[dict[str, Any]]:
        files: list[dict[str, Any]] = []

        def walk(nodes: list[dict[str, Any]], prefix: str) -> None:
            for node in nodes:
                name = node.get("name") or node.get("file_name") or ""
                path = f"{prefix}/{name}" if prefix else name
                children = ((node.get("dir") or {}).get("resources")) or []
                is_dir = bool(node.get("is_dir")) or node.get("kind") == "drive#folder" or bool(children)
                if is_dir and children:
                    walk(children, path)
                    continue
                if is_dir:
                    continue
                index = node.get("file_index")
                files.append(
                    {
                        "index": len(files) if index in (None, "") else int(index),
                        "name": path,
                        "size": int(node.get("file_size") or 0),
                        "priority": 1,
                    }
                )

        walk(resources, "")
        # Keep file_index order if present.
        files.sort(key=lambda item: item["index"])
        for i, item in enumerate(files):
            if item["index"] != i and all(f.get("index") is not None for f in files):
                break
        return files

    async def list_roots(self) -> list[dict[str, Any]]:
        await self.ensure_ready()
        data = await self._get(
            "/drive/v1/files",
            {
                "space": self.target,
                "limit": "200",
                "parent_id": "",
                "page_token": "",
                "filters": json.dumps({"kind": {"eq": "drive#folder"}}),
                "with": "withCategoryDiskMountPath,withCategoryDownloadPath",
            },
        )
        self.download_roots = data.get("files") or []
        return self.download_roots

    async def get_traffic(self) -> dict[str, Any]:
        await self.ensure_ready()
        data = await self._get("/flow/v1/about", {"scene": "DownloadUrl"})
        traffic = parse_traffic(data.get("limit"), data.get("usage"))
        traffic["source"] = "flow"
        traffic["enabled"] = bool(data.get("enabled"))
        if traffic["limit"] or traffic["usage"] or data.get("enabled"):
            return traffic
        log_error("traffic", "未能读取迅雷高速下载剩余流量", payload=data)
        return {"limit": 0, "usage": 0, "remaining": 0, "source": "flow", "enabled": False}

    async def list_children(self, parent_id: str) -> list[dict[str, Any]]:
        data = await self._get(
            "/drive/v1/files",
            {
                "space": self.target,
                "limit": "200",
                "parent_id": parent_id,
                "page_token": "",
                "filters": json.dumps({"kind": {"eq": "drive#folder"}}),
            },
        )
        return data.get("files") or []

    async def mkdir(self, parent_id: str, name: str) -> dict[str, Any]:
        data = await self._post(
            "/drive/v1/files",
            {
                "parent_id": parent_id,
                "name": name,
                "space": self.target,
                "kind": "drive#folder",
            },
        )
        folder = data.get("file") or data
        if not folder.get("id"):
            raise XunleiError(f"创建目录失败: {name}")
        return folder

    async def resolve_folder(self, path: str, create: bool = True) -> tuple[str, str]:
        await self.ensure_ready()
        roots = self.download_roots or await self.list_roots()
        if not path:
            if not roots:
                raise XunleiError("未找到迅雷下载根目录")
            root = roots[0]
            alias = ((root.get("params") or {}).get("AliasPath") or root.get("name") or "").rstrip("/")
            return root["id"], alias

        segs = [part for part in path.replace("\\", "/").strip("/").split("/") if part]
        matched_root = None
        remaining = segs
        matched_len = -1
        real_or_alias_path = "/" + "/".join(segs)
        for root in roots:
            params = root.get("params") or {}
            candidates = [
                (params.get("AliasPath") or "").rstrip("/"),
                (root.get("name") or "").rstrip("/"),
                (params.get("RealPath") or "").rstrip("/"),
            ]
            for candidate in candidates:
                if not candidate:
                    continue
                cand_segs = [part for part in candidate.strip("/").split("/") if part]
                if cand_segs and segs[: len(cand_segs)] == cand_segs and len(cand_segs) > matched_len:
                    matched_root = root
                    remaining = segs[len(cand_segs) :]
                    matched_len = len(cand_segs)

        if not matched_root:
            available = []
            for root in roots:
                params = root.get("params") or {}
                available.append((params.get("AliasPath") or root.get("name") or "").rstrip("/"))
            log_error("mapping", "保存路径无法匹配迅雷下载根目录", path=path, roots=available)
            raise XunleiError(f"无法匹配迅雷下载目录: {path}")

        current_id = matched_root["id"]
        current_alias = ((matched_root.get("params") or {}).get("AliasPath") or matched_root.get("name") or "").rstrip("/")
        for segment in remaining:
            children = await self.list_children(current_id)
            found = next((child for child in children if (child.get("name") or "").rstrip("/").split("/")[-1] == segment), None)
            if not found:
                if not create:
                    raise XunleiError(f"目录不存在: {current_alias}/{segment}")
                found = await self.mkdir(current_id, segment)
            current_id = found["id"]
            current_alias = ((found.get("params") or {}).get("AliasPath") or f"{current_alias}/{segment}").rstrip("/")
        return current_id, current_alias or real_or_alias_path

    async def create_task(
        self,
        url: str,
        name: str,
        file_name: str,
        file_size: int,
        parent_folder_id: str,
        parent_folder_path: str,
        total_file_count: int,
        selected_indexes: list[int] | None = None,
    ) -> dict[str, Any]:
        await self.ensure_ready()
        params: dict[str, Any] = {
            "url": url,
            "target": self.target,
            "total_file_count": str(total_file_count),
            "parent_folder_id": parent_folder_id,
            "parent_folder_path": parent_folder_path,
        }
        if total_file_count > 1:
            if selected_indexes is None or len(selected_indexes) == total_file_count:
                params["sub_file_index"] = "-1"
            else:
                params["sub_file_index"] = ",".join(str(i) for i in selected_indexes)
        body = {
            "type": "user#download-url",
            "name": name,
            "file_name": file_name,
            "file_size": str(file_size),
            "space": self.target,
            "params": params,
        }
        data = await self._post("/drive/v1/task", body)
        task = data.get("task") or {}
        if not task.get("id"):
            message = data.get("error_description") or data.get("error") or "创建迅雷任务失败"
            log_error("xunlei", "创建任务失败", name=name, path=parent_folder_path, error=message)
            raise XunleiError(message)
        log_info(
            "xunlei",
            "已创建下载任务",
            task_id=task.get("id"),
            name=name,
            path=parent_folder_path,
            files=total_file_count,
        )
        return task

    async def list_tasks(self) -> list[dict[str, Any]]:
        await self.ensure_ready()
        tasks: list[dict[str, Any]] = []
        page_token = ""
        filters = {
            "phase": {
                "in": "PHASE_TYPE_PENDING,PHASE_TYPE_RUNNING,PHASE_TYPE_PAUSED,PHASE_TYPE_ERROR,PHASE_TYPE_COMPLETE"
            },
            "type": {"in": "user#download-url,user#download"},
        }
        while True:
            data = await self._get(
                "/drive/v1/tasks",
                {
                    "space": self.target,
                    "limit": "100",
                    "page_token": page_token,
                    "filters": json.dumps(filters),
                },
            )
            tasks.extend(data.get("tasks") or [])
            page_token = data.get("next_page_token") or ""
            if not page_token:
                break
        return tasks

    async def get_task(self, task_id: str) -> dict[str, Any] | None:
        await self.ensure_ready()
        data = await self._get(
            "/drive/v1/tasks",
            {
                "space": self.target,
                "limit": "10",
                "page_token": "",
                "filters": json.dumps({"id": {"in": task_id}}),
            },
        )
        tasks = data.get("tasks") or []
        return tasks[0] if tasks else None

    async def operate_task(self, task_id: str, phase: str, task_type: str = "user#download-url") -> dict[str, Any]:
        return await self._patch(
            "/drive/v1/task",
            {
                "space": self.target,
                "type": task_type,
                "id": task_id,
                "set_params": {"spec": json.dumps({"phase": phase})},
            },
        )

    async def delete_tasks(self, task_ids: list[str]) -> None:
        await self.ensure_ready()
        query = [("space", self.target)]
        for task_id in task_ids:
            query.append(("task_ids", task_id))
        await self._request("DELETE", "/drive/v1/tasks", params=query)

    async def delete_file(self, file_id: str) -> None:
        await self.ensure_ready()
        await self._request("DELETE", f"/drive/v1/files/{file_id}", params={"space": self.target})

    async def rename_file(self, file_id: str, name: str) -> dict[str, Any]:
        return await self._patch(f"/drive/v1/files/{file_id}", {"id": file_id, "name": name, "space": self.target})

    async def move_file(self, file_id: str, parent_id: str) -> dict[str, Any]:
        await self.ensure_ready()
        return await self._request(
            "PATCH",
            f"/drive/v1/files/{file_id}",
            params={"space": self.target},
            json_body={"id": file_id, "parent_id": parent_id, "space": self.target},
        )

    async def find_child(self, parent_id: str, name: str) -> dict[str, Any] | None:
        data = await self._get(
            "/drive/v1/files",
            {
                "space": self.target,
                "limit": "200",
                "parent_id": parent_id,
                "page_token": "",
            },
        )
        for item in data.get("files") or []:
            item_name = (item.get("name") or "").rstrip("/").split("/")[-1]
            if item_name == name:
                return item
        return None

    async def _detect_cgi(self, token: str) -> None:
        last_error = "未找到迅雷入口"
        for prefix in CGI_CANDIDATES:
            url = self.fnos.base_url + prefix + "/"
            response = await self._http.get(url, headers={"Cookie": f"fnos-token={token}"})
            if response.status_code == 200 and "uiauth" in response.text:
                self.cgi_base = self.fnos.base_url + prefix
                return
            last_error = f"{prefix} -> HTTP {response.status_code}"
        raise XunleiError(last_error)

    async def _refresh_pan_auth(self, token: str) -> None:
        response = await self._http.get(
            self.cgi_base + "/",
            headers={"Cookie": f"fnos-token={token}"},
        )
        match = UIAUTH_RE.search(response.text)
        if not match:
            raise XunleiError("未能从迅雷页面提取 pan_auth")
        self.pan_auth = match.group(1)

    async def _resolve_target(self) -> None:
        data = await self._get("/drive/v1/tasks", {"type": "user#runner", "limit": "20"})
        for task in data.get("tasks") or []:
            target = ((task.get("params") or {}).get("target")) or ""
            if target:
                self.target = target
                self.device_name = task.get("name") or ""
                return
        raise XunleiError("未找到迅雷设备标识")

    async def _get(self, path: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        return await self._request("GET", path, params=params)

    async def _post(self, path: str, body: dict[str, Any]) -> dict[str, Any]:
        return await self._request("POST", path, json_body=body)

    async def _patch(self, path: str, body: dict[str, Any]) -> dict[str, Any]:
        return await self._request("PATCH", path, json_body=body)

    async def _request(
        self,
        method: str,
        path: str,
        params: dict[str, Any] | list[tuple[str, str]] | None = None,
        json_body: dict[str, Any] | None = None,
        retry: bool = True,
    ) -> dict[str, Any]:
        token = await self.fnos.ensure_login()
        if not self.cgi_base:
            await self._detect_cgi(token)
        if not self.pan_auth:
            await self._refresh_pan_auth(token)
        query: list[tuple[str, str]] = [("pan_auth", self.pan_auth), ("device_space", "")]
        if isinstance(params, dict):
            query.extend((str(k), str(v)) for k, v in params.items() if v is not None)
        elif isinstance(params, list):
            query.extend(params)
        url = f"{self.cgi_base}{path}?{urlencode(query, quote_via=quote)}"
        headers = {
            "Cookie": f"fnos-token={token}",
            "pan-auth": self.pan_auth,
        }
        response = await self._http.request(method, url, headers=headers, json=json_body)
        if self._auth_invalid(response) and retry:
            log_error("xunlei", "迅雷鉴权失效，准备重试", method=method, path=path, status=response.status_code)
            await self.refresh()
            return await self._request(method, path, params=params, json_body=json_body, retry=False)
        if response.status_code >= 400:
            message = self._error_text(response)
            log_error("xunlei", "迅雷接口返回错误", method=method, path=path, status=response.status_code, error=message)
            raise XunleiError(message)
        if not response.content:
            return {}
        try:
            data = response.json()
        except json.JSONDecodeError as exc:
            log_error("xunlei", "迅雷接口返回了无法解析的内容", method=method, path=path, body=response.text[:300])
            raise XunleiError(response.text[:300]) from exc
        if isinstance(data, dict) and data.get("error"):
            message = data.get("error_description") or data.get("error")
            log_error("xunlei", "迅雷接口业务错误", method=method, path=path, error=message)
            raise XunleiError(message)
        if path not in {"/drive/v1/tasks", "/drive/v1/files"}:
            log_info("xunlei", "迅雷接口调用成功", method=method, path=path, status=response.status_code)
        return data if isinstance(data, dict) else {"data": data}

    def _auth_invalid(self, response: httpx.Response) -> bool:
        text = response.text.strip()
        if response.status_code in (401, 403) and ("invalid token" in text or "checkAuth" in text or "permission_deny" in text):
            return True
        if text.startswith("{"):
            try:
                data = response.json()
            except json.JSONDecodeError:
                return False
            err = str(data.get("error") or "")
            return data.get("error_code") in (401, 403) or "checkAuth failed" in err
        return text.startswith("invalid token")

    def _error_text(self, response: httpx.Response) -> str:
        try:
            data = response.json()
            return str(data.get("error_description") or data.get("error") or data)
        except Exception:
            return response.text[:300] or f"HTTP {response.status_code}"
