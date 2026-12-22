from __future__ import annotations

import json
import secrets
from typing import Any

from fastapi import APIRouter, Depends, Form, HTTPException, Request, Response
from fastapi.responses import JSONResponse, PlainTextResponse

from xunbit import __version__
from xunbit.config import Settings, get_settings
from xunbit.service import DownloadService
from xunbit.store import files_of

router = APIRouter(prefix="/api/v2")
SESSIONS: dict[str, str] = {}


def get_service(request: Request) -> DownloadService:
    return request.app.state.service


def _authorized(request: Request, settings: Settings) -> bool:
    auth = request.headers.get("authorization") or ""
    if auth.lower().startswith("bearer "):
        token = auth.split(" ", 1)[1].strip()
        return bool(settings.qbit_api_key) and token == settings.qbit_api_key
    sid = request.cookies.get("SID")
    return bool(sid and sid in SESSIONS)


async def require_auth(request: Request, settings: Settings = Depends(get_settings)) -> None:
    if not _authorized(request, settings):
        raise HTTPException(status_code=403, detail="Forbidden")


def _hashes(value: str | None, service: DownloadService) -> list[str]:
    if not value:
        return []
    if value == "all":
        return [task["hash"] for task in service.store.list_tasks()]
    return [item.strip().lower() for item in value.split("|") if item.strip()]


def _truthy(value: Any) -> bool:
    return str(value).strip().lower() in {"1", "true", "yes", "on"}


@router.api_route("/auth/login", methods=["GET", "POST"])
async def login(
    request: Request,
    username: str = Form(""),
    password: str = Form(""),
    settings: Settings = Depends(get_settings),
) -> Response:
    if request.method == "GET":
        username = request.query_params.get("username", username)
        password = request.query_params.get("password", password)
    if username == settings.qbit_user and password == settings.qbit_pass:
        sid = secrets.token_hex(16)
        SESSIONS[sid] = username
        response = PlainTextResponse("Ok.")
        response.set_cookie("SID", sid, path="/")
        return response
    return PlainTextResponse("Fails.")


@router.post("/auth/logout")
async def logout(request: Request) -> Response:
    sid = request.cookies.get("SID")
    if sid:
        SESSIONS.pop(sid, None)
    response = PlainTextResponse("")
    response.delete_cookie("SID")
    return response


@router.api_route("/app/version", methods=["GET", "POST"], dependencies=[Depends(require_auth)])
async def app_version() -> PlainTextResponse:
    return PlainTextResponse("v5.0.0")


@router.get("/app/webapiVersion", dependencies=[Depends(require_auth)])
async def webapi_version() -> PlainTextResponse:
    return PlainTextResponse("2.11.2")


@router.get("/app/preferences", dependencies=[Depends(require_auth)])
async def preferences(service: DownloadService = Depends(get_service)) -> dict[str, Any]:
    trackers = service.store.get_kv("add_trackers", "")
    return {
        "save_path": service.settings.default_save_path,
        "temp_path_enabled": False,
        "add_trackers_enabled": bool(trackers),
        "add_trackers": trackers,
        "dht": True,
        "queueing_enabled": False,
    }


@router.post("/app/setPreferences", dependencies=[Depends(require_auth)])
async def set_preferences(
    json_body: str = Form("", alias="json"),
    service: DownloadService = Depends(get_service),
) -> PlainTextResponse:
    if json_body:
        try:
            data = json.loads(json_body)
        except json.JSONDecodeError:
            data = {}
        if "add_trackers" in data:
            service.store.set_kv("add_trackers", str(data.get("add_trackers") or ""))
        if data.get("save_path"):
            service.store.set_kv("save_path", str(data["save_path"]))
    return PlainTextResponse("")


@router.post("/torrents/add", dependencies=[Depends(require_auth)])
async def torrents_add(
    request: Request,
    service: DownloadService = Depends(get_service),
) -> PlainTextResponse:
    form = await request.form()
    urls = str(form.get("urls") or "")
    save_path = str(form.get("savepath") or form.get("save_path") or service.settings.default_save_path)
    category = str(form.get("category") or "")
    tags = str(form.get("tags") or "")
    rename = str(form.get("rename") or "")
    paused = _truthy(form.get("paused")) or _truthy(form.get("stopped"))

    added = 0
    files = form.getlist("torrents") if hasattr(form, "getlist") else []
    for upload in files:
        if not hasattr(upload, "read"):
            continue
        data = await upload.read()
        if not data:
            continue
        await service.add_torrent_bytes(
            data,
            filename=getattr(upload, "filename", "") or "",
            save_path=save_path,
            category=category,
            tags=tags,
            paused=paused,
            rename=rename,
        )
        added += 1

    for url in [line.strip() for line in urls.splitlines() if line.strip()]:
        preferred = ""
        if url.startswith("magnet:"):
            preferred = ""
        await service.add_url(
            url,
            save_path=save_path,
            category=category,
            tags=tags,
            paused=paused,
            rename=rename,
            preferred_hash=preferred,
        )
        added += 1

    if added == 0:
        return PlainTextResponse("Fails.")
    return PlainTextResponse("Ok.")


@router.get("/torrents/info", dependencies=[Depends(require_auth)])
async def torrents_info(
    request: Request,
    service: DownloadService = Depends(get_service),
) -> list[dict[str, Any]]:
    await service.sync()
    hashes = request.query_params.get("hashes")
    category = request.query_params.get("category")
    tag = request.query_params.get("tag")
    wanted = set(_hashes(hashes, service)) if hashes else None
    result = []
    for task in service.store.list_tasks():
        if wanted is not None and task["hash"] not in wanted:
            continue
        if category is not None and (task.get("category") or "") != category:
            continue
        if tag:
            tags = [item.strip() for item in (task.get("tags") or "").split(",") if item.strip()]
            if tag not in tags:
                continue
        result.append(service.torrent_info(task))
    return result


@router.get("/torrents/properties", dependencies=[Depends(require_auth)])
async def torrents_properties(hash: str, service: DownloadService = Depends(get_service)) -> dict[str, Any]:
    await service.sync()
    task = service.store.get_task(hash)
    if not task:
        raise HTTPException(status_code=404, detail="Not Found")
    info = service.torrent_info(task)
    return {
        "save_path": info["save_path"],
        "creation_date": info["added_on"],
        "piece_size": 0,
        "comment": "",
        "total_size": info["size"],
        "pieces_have": 0,
        "pieces_num": 0,
        "nb_connections": 0,
        "share_ratio": 0,
        "addition_date": info["added_on"],
        "completion_date": info["completion_on"],
        "created_by": "XunBit",
        "dl_speed": info["dlspeed"],
        "eta": info["eta"],
        "peers": 0,
    }


@router.get("/torrents/files", dependencies=[Depends(require_auth)])
async def torrents_files(hash: str, service: DownloadService = Depends(get_service)) -> list[dict[str, Any]]:
    task = service.store.get_task(hash)
    if not task:
        raise HTTPException(status_code=404, detail="Not Found")
    files = files_of(task)
    if not files and task.get("magnet"):
        try:
            parsed = await service.xunlei.parse_url(task["magnet"])
            files = service.xunlei.flatten_files(parsed["resources"])
            service.store.update_task(hash, files_json=json.dumps(files, ensure_ascii=False), size=sum(item["size"] for item in files))
        except Exception:
            files = []
    progress = float(task.get("progress") or 0)
    result = []
    for item in files:
        result.append(
            {
                "index": int(item.get("index") or 0),
                "name": item.get("name") or "",
                "size": int(item.get("size") or 0),
                "progress": progress,
                "priority": int(item.get("priority") or 1),
                "is_seed": progress >= 1,
                "piece_range": [0, 0],
                "availability": progress,
            }
        )
    return result


@router.post("/torrents/start", dependencies=[Depends(require_auth)])
@router.post("/torrents/resume", dependencies=[Depends(require_auth)])
async def torrents_start(hashes: str = Form(...), service: DownloadService = Depends(get_service)) -> PlainTextResponse:
    await service.start(_hashes(hashes, service))
    return PlainTextResponse("")


@router.post("/torrents/stop", dependencies=[Depends(require_auth)])
@router.post("/torrents/pause", dependencies=[Depends(require_auth)])
async def torrents_stop(hashes: str = Form(...), service: DownloadService = Depends(get_service)) -> PlainTextResponse:
    await service.pause(_hashes(hashes, service))
    return PlainTextResponse("")


@router.post("/torrents/delete", dependencies=[Depends(require_auth)])
async def torrents_delete(
    hashes: str = Form(...),
    deleteFiles: str = Form("false"),
    service: DownloadService = Depends(get_service),
) -> PlainTextResponse:
    await service.delete(_hashes(hashes, service), _truthy(deleteFiles))
    return PlainTextResponse("")


@router.post("/torrents/filePrio", dependencies=[Depends(require_auth)])
async def torrents_file_prio(
    hash: str = Form(...),
    id: str = Form(...),
    priority: int = Form(...),
    service: DownloadService = Depends(get_service),
) -> PlainTextResponse:
    indexes = [int(item) for item in id.split("|") if item.strip().isdigit()]
    await service.set_file_priority(hash.lower(), indexes, priority)
    return PlainTextResponse("")


@router.post("/torrents/renameFile", dependencies=[Depends(require_auth)])
async def torrents_rename_file(
    hash: str = Form(...),
    oldPath: str = Form(...),
    newPath: str = Form(...),
    service: DownloadService = Depends(get_service),
) -> PlainTextResponse:
    await service.rename_file(hash.lower(), oldPath, newPath)
    return PlainTextResponse("")


@router.post("/torrents/renameFolder", dependencies=[Depends(require_auth)])
async def torrents_rename_folder(
    hash: str = Form(...),
    oldPath: str = Form(...),
    newPath: str = Form(...),
    service: DownloadService = Depends(get_service),
) -> PlainTextResponse:
    await service.rename_file(hash.lower(), oldPath, newPath)
    return PlainTextResponse("")


@router.post("/torrents/rename", dependencies=[Depends(require_auth)])
async def torrents_rename(
    hash: str = Form(...),
    name: str = Form(...),
    service: DownloadService = Depends(get_service),
) -> PlainTextResponse:
    service.store.update_task(hash.lower(), name=name)
    return PlainTextResponse("")


@router.post("/torrents/setSavePath", dependencies=[Depends(require_auth)])
async def torrents_set_save_path(
    request: Request,
    service: DownloadService = Depends(get_service),
) -> PlainTextResponse:
    form = await request.form()
    hashes = str(form.get("hashes") or form.get("id") or "")
    path = str(form.get("path") or form.get("location") or "")
    await service.set_save_path(_hashes(hashes, service), path)
    return PlainTextResponse("")


@router.post("/torrents/setLocation", dependencies=[Depends(require_auth)])
async def torrents_set_location(
    hashes: str = Form(...),
    location: str = Form(...),
    service: DownloadService = Depends(get_service),
) -> PlainTextResponse:
    await service.set_save_path(_hashes(hashes, service), location)
    return PlainTextResponse("")


@router.post("/torrents/setAutoManagement", dependencies=[Depends(require_auth)])
async def torrents_set_auto_management() -> PlainTextResponse:
    return PlainTextResponse("")


@router.post("/torrents/setCategory", dependencies=[Depends(require_auth)])
async def torrents_set_category(
    hashes: str = Form(...),
    category: str = Form(""),
    service: DownloadService = Depends(get_service),
) -> PlainTextResponse:
    for infohash in _hashes(hashes, service):
        service.store.update_task(infohash, category=category)
        if category:
            service.store.save_category(category)
    return PlainTextResponse("")


@router.post("/torrents/addTags", dependencies=[Depends(require_auth)])
async def torrents_add_tags(
    hashes: str = Form(...),
    tags: str = Form(""),
    service: DownloadService = Depends(get_service),
) -> PlainTextResponse:
    extra = [item.strip() for item in tags.split(",") if item.strip()]
    for infohash in _hashes(hashes, service):
        task = service.store.get_task(infohash)
        if not task:
            continue
        current = [item.strip() for item in (task.get("tags") or "").split(",") if item.strip()]
        for tag in extra:
            if tag not in current:
                current.append(tag)
        service.store.update_task(infohash, tags=",".join(current))
    return PlainTextResponse("")


@router.get("/torrents/categories", dependencies=[Depends(require_auth)])
async def torrents_categories(service: DownloadService = Depends(get_service)) -> dict[str, Any]:
    return service.store.list_categories()


@router.post("/torrents/createCategory", dependencies=[Depends(require_auth)])
async def torrents_create_category(
    category: str = Form(...),
    savePath: str = Form(""),
    service: DownloadService = Depends(get_service),
) -> PlainTextResponse:
    service.store.save_category(category, savePath)
    return PlainTextResponse("")


@router.get("/transfer/info", dependencies=[Depends(require_auth)])
async def transfer_info(service: DownloadService = Depends(get_service)) -> dict[str, Any]:
    await service.sync()
    dl = sum(int(task.get("dlspeed") or 0) for task in service.store.list_tasks())
    return {
        "dl_info_speed": dl,
        "dl_info_data": 0,
        "up_info_speed": 0,
        "up_info_data": 0,
        "dl_rate_limit": 0,
        "up_rate_limit": 0,
        "dht_nodes": 0,
        "connection_status": "connected",
    }


@router.get("/app/buildInfo", dependencies=[Depends(require_auth)])
async def build_info() -> dict[str, str]:
    return {"qt": "", "libtorrent": "", "boost": "", "openssl": "", "bitness": "64", "platform": "xunbit", "version": __version__}
