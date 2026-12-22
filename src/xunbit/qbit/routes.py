from __future__ import annotations

import json
import secrets
import time
from typing import Any

from fastapi import APIRouter, Depends, Form, HTTPException, Request, Response
from fastapi.responses import PlainTextResponse

from xunbit import __version__
from xunbit.config import Settings, get_settings
from xunbit.security import verify_secret
from xunbit.service import DownloadService
from xunbit.store import files_of, trackers_of

router = APIRouter(prefix="/api/v2")
SESSIONS: dict[str, str] = {}
SYNC_RID = 0


def get_service(request: Request) -> DownloadService:
    return request.app.state.service


def _cookie_sid(request: Request) -> str:
    for key, value in request.cookies.items():
        if key == "SID" or key.startswith("QBT_SID"):
            return value
    return ""


def _authorized(request: Request, settings: Settings) -> bool:
    auth = request.headers.get("authorization") or ""
    if auth.lower().startswith("bearer "):
        token = auth.split(" ", 1)[1].strip()
        return bool(settings.qbit_api_key) and verify_secret(token, settings.qbit_api_key)
    sid = _cookie_sid(request)
    return bool(sid and sid in SESSIONS)


async def require_auth(request: Request, settings: Settings = Depends(get_settings)) -> None:
    if not _authorized(request, settings):
        raise HTTPException(status_code=403, detail="Forbidden")


def _hashes(value: str | None, service: DownloadService) -> list[str]:
    if not value:
        return []
    if value == "all":
        return [task["hash"] for task in service.store.list_tasks()]
    return [item.strip().lower() for item in value.replace(",", "|").split("|") if item.strip()]


def _truthy(value: Any) -> bool:
    return str(value).strip().lower() in {"1", "true", "yes", "on"}


async def _form_or_query(request: Request, *names: str) -> dict[str, str]:
    values = {name: request.query_params.get(name, "") for name in names}
    if request.method != "GET":
        try:
            form = await request.form()
        except Exception:
            form = {}
        for name in names:
            if form.get(name) not in (None, ""):
                values[name] = str(form.get(name))
    return values


def _ok() -> PlainTextResponse:
    return PlainTextResponse("")


def _resolve_download_path(form: Any, service: DownloadService) -> str:
    requested = form.get("useDownloadPath")
    enabled = service.settings.temp_path_enabled if requested in (None, "") else _truthy(requested)
    if not enabled:
        return ""
    return str(form.get("downloadPath") or service.settings.temp_path or "").strip()


def _preferences(service: DownloadService) -> dict[str, Any]:
    stored = service.store.get_kv("preferences", "")
    data: dict[str, Any] = {}
    if stored:
        try:
            parsed = json.loads(stored)
            if isinstance(parsed, dict):
                data = parsed
        except json.JSONDecodeError:
            data = {}
    trackers = service.store.get_kv("add_trackers", data.get("add_trackers") or "")
    save_path = service.store.get_kv("save_path", "") or service.settings.default_save_path
    defaults = {
        "locale": "zh_CN",
        "create_subfolder_enabled": True,
        "start_paused_enabled": False,
        "auto_delete_mode": 0,
        "preallocate_all": False,
        "incomplete_files_ext": False,
        "auto_tmm_enabled": False,
        "torrent_changed_tmm_enabled": False,
        "save_path_changed_tmm_enabled": False,
        "category_changed_tmm_enabled": False,
        "save_path": save_path,
        "temp_path_enabled": bool(service.settings.temp_path_enabled),
        "temp_path": service.settings.temp_path or save_path,
        "scan_dirs": {},
        "export_dir": "",
        "export_dir_fin": "",
        "mail_notification_enabled": False,
        "autorun_enabled": False,
        "autorun_program": "",
        "queueing_enabled": False,
        "max_active_downloads": 3,
        "max_active_torrents": 5,
        "max_active_uploads": 3,
        "dont_count_slow_torrents": False,
        "slow_torrent_dl_rate_threshold": 2,
        "slow_torrent_ul_rate_threshold": 2,
        "slow_torrent_inactive_timer": 60,
        "max_ratio_enabled": False,
        "max_ratio": -1,
        "max_seeding_time_enabled": False,
        "max_seeding_time": -1,
        "max_ratio_act": 0,
        "listen_port": 6881,
        "upnp": False,
        "random_port": False,
        "dl_limit": int(service.store.get_kv("dl_limit", "0") or 0),
        "up_limit": int(service.store.get_kv("up_limit", "0") or 0),
        "max_connec": 500,
        "max_connec_per_torrent": 100,
        "max_uploads": -1,
        "max_uploads_per_torrent": -1,
        "enable_utp": True,
        "limit_utp_rate": True,
        "limit_tcp_overhead": False,
        "limit_lan_peers": True,
        "dht": True,
        "pex": True,
        "lsd": True,
        "encryption": 0,
        "anonymous_mode": False,
        "proxy_type": 0,
        "proxy_ip": "",
        "proxy_port": 8080,
        "proxy_peer_connections": False,
        "ip_filter_enabled": False,
        "banned_IPs": "",
        "add_trackers_enabled": bool(trackers),
        "add_trackers": trackers,
        "web_ui_username": service.settings.qbit_user,
        "bypass_local_auth": False,
        "bypass_auth_subnet_whitelist_enabled": False,
        "use_https": False,
        "dyndns_enabled": False,
        "rss_processing_enabled": False,
        "rss_refresh_interval": 30,
        "rss_max_articles_per_feed": 50,
        "rss_auto_downloading_enabled": False,
    }
    defaults.update(data)
    defaults["save_path"] = save_path
    defaults["add_trackers"] = trackers
    defaults["add_trackers_enabled"] = bool(trackers) or bool(defaults.get("add_trackers_enabled"))
    return defaults


def _match_filter(task: dict[str, Any], info: dict[str, Any], filt: str) -> bool:
    state = str(info.get("state") or "")
    progress = float(info.get("progress") or 0)
    paused = bool(task.get("paused")) or state.startswith("stopped") or state.startswith("paused")
    if not filt or filt == "all":
        return True
    if filt in {"downloading", "resumed", "running"}:
        return state in {"downloading", "metaDL", "queuedDL", "stalledDL", "forcedDL", "checkingDL"}
    if filt in {"seeding", "completed"}:
        return progress >= 1 or state in {"uploading", "stalledUP", "queuedUP", "stoppedUP", "pausedUP", "forcedUP"}
    if filt in {"stopped", "paused"}:
        return paused
    if filt == "active":
        return int(info.get("dlspeed") or 0) > 0 or int(info.get("upspeed") or 0) > 0
    if filt == "inactive":
        return int(info.get("dlspeed") or 0) == 0 and int(info.get("upspeed") or 0) == 0
    if filt == "stalled":
        return state in {"stalledDL", "stalledUP"}
    if filt in {"stalled_uploading"}:
        return state == "stalledUP"
    if filt in {"stalled_downloading"}:
        return state == "stalledDL"
    if filt in {"errored", "error"}:
        return state in {"error", "missingFiles"}
    return True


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
    if username == settings.qbit_user and verify_secret(password, settings.qbit_pass):
        sid = secrets.token_hex(16)
        SESSIONS[sid] = username
        response = PlainTextResponse("Ok.")
        response.set_cookie("SID", sid, path="/")
        response.set_cookie(f"QBT_SID_{settings.xunbit_port}", sid, path="/")
        return response
    return PlainTextResponse("Fails.")


@router.post("/auth/logout")
async def logout(request: Request) -> Response:
    sid = _cookie_sid(request)
    if sid:
        SESSIONS.pop(sid, None)
    response = PlainTextResponse("")
    response.delete_cookie("SID")
    return response


@router.api_route("/app/version", methods=["GET", "POST"], dependencies=[Depends(require_auth)])
async def app_version() -> PlainTextResponse:
    return PlainTextResponse("v5.0.0")


@router.api_route("/app/webapiVersion", methods=["GET", "POST"], dependencies=[Depends(require_auth)])
async def webapi_version() -> PlainTextResponse:
    return PlainTextResponse("2.11.4")


@router.api_route("/app/buildInfo", methods=["GET", "POST"], dependencies=[Depends(require_auth)])
async def build_info() -> dict[str, str]:
    return {
        "qt": "",
        "libtorrent": "",
        "boost": "",
        "openssl": "",
        "bitness": "64",
        "platform": "xunbit",
        "version": __version__,
    }


@router.api_route("/app/shutdown", methods=["GET", "POST"], dependencies=[Depends(require_auth)])
async def shutdown() -> PlainTextResponse:
    return _ok()


@router.api_route("/app/preferences", methods=["GET", "POST"], dependencies=[Depends(require_auth)])
async def preferences(service: DownloadService = Depends(get_service)) -> dict[str, Any]:
    return _preferences(service)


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
        if isinstance(data, dict):
            current = _preferences(service)
            current.update(data)
            service.store.set_kv("preferences", json.dumps(current, ensure_ascii=False))
            if "add_trackers" in data:
                service.store.set_kv("add_trackers", str(data.get("add_trackers") or ""))
            if data.get("save_path"):
                service.store.set_kv("save_path", str(data["save_path"]))
            if "temp_path_enabled" in data or "temp_path" in data:
                settings = get_settings()
                if "temp_path_enabled" in data:
                    settings.temp_path_enabled = bool(data.get("temp_path_enabled"))
                if "temp_path" in data:
                    settings.temp_path = str(data.get("temp_path") or "")
                from xunbit.config import reload_settings, save_settings

                save_settings(settings)
                reload_settings()
                service.apply_settings(get_settings())
            if "dl_limit" in data:
                service.store.set_kv("dl_limit", str(int(data.get("dl_limit") or 0)))
            if "up_limit" in data:
                service.store.set_kv("up_limit", str(int(data.get("up_limit") or 0)))
    return _ok()


@router.api_route("/app/defaultSavePath", methods=["GET", "POST"], dependencies=[Depends(require_auth)])
async def default_save_path(service: DownloadService = Depends(get_service)) -> PlainTextResponse:
    path = service.store.get_kv("save_path", "") or service.settings.default_save_path
    return PlainTextResponse(path)


@router.api_route("/app/cookies", methods=["GET", "POST"], dependencies=[Depends(require_auth)])
async def app_cookies() -> list[Any]:
    return []


@router.post("/app/setCookies", dependencies=[Depends(require_auth)])
async def set_cookies() -> PlainTextResponse:
    return _ok()


@router.api_route("/log/main", methods=["GET", "POST"], dependencies=[Depends(require_auth)])
async def log_main() -> list[Any]:
    return []


@router.api_route("/log/peers", methods=["GET", "POST"], dependencies=[Depends(require_auth)])
async def log_peers() -> list[Any]:
    return []


@router.post("/torrents/add", dependencies=[Depends(require_auth)])
async def torrents_add(
    request: Request,
    service: DownloadService = Depends(get_service),
) -> PlainTextResponse:
    form = await request.form()
    urls = str(form.get("urls") or "")
    save_path = str(form.get("savepath") or form.get("save_path") or service.settings.default_save_path)
    download_path = _resolve_download_path(form, service)
    category = str(form.get("category") or "")
    tags = str(form.get("tags") or "")
    rename = str(form.get("rename") or "")
    paused = _truthy(form.get("paused")) or _truthy(form.get("stopped"))
    extra = {
        "auto_tmm": 1 if _truthy(form.get("autoTMM")) else 0,
        "dl_limit": int(form.get("dlLimit") or 0),
        "up_limit": int(form.get("upLimit") or 0),
        "ratio_limit": float(form.get("ratioLimit") or -1),
        "seeding_time_limit": int(form.get("seedingTimeLimit") or -1),
        "inactive_seeding_time_limit": int(form.get("inactiveSeedingTimeLimit") or -1),
        "seq_dl": 1 if _truthy(form.get("sequentialDownload")) else 0,
        "f_l_piece_prio": 1 if _truthy(form.get("firstLastPiecePrio")) else 0,
        "force_start": 1 if _truthy(form.get("forced")) else 0,
        "download_path": download_path,
    }

    added = 0
    files = form.getlist("torrents") if hasattr(form, "getlist") else []
    for upload in files:
        if not hasattr(upload, "read"):
            continue
        data = await upload.read()
        if not data:
            continue
        try:
            await service.add_torrent_bytes(
                data,
                filename=getattr(upload, "filename", "") or "",
                save_path=save_path,
                category=category,
                tags=tags,
                paused=paused,
                rename=rename,
                extra=extra,
            )
        except Exception:
            return PlainTextResponse("Fails.")
        added += 1

    for url in [line.strip() for line in urls.splitlines() if line.strip()]:
        try:
            await service.add_url(
                url,
                save_path=save_path,
                category=category,
                tags=tags,
                paused=paused,
                rename=rename,
                extra=extra,
            )
        except Exception:
            return PlainTextResponse("Fails.")
        added += 1

    if added == 0:
        return PlainTextResponse("Fails.")
    return PlainTextResponse("Ok.")


@router.api_route("/torrents/info", methods=["GET", "POST"], dependencies=[Depends(require_auth)])
async def torrents_info(
    request: Request,
    service: DownloadService = Depends(get_service),
) -> list[dict[str, Any]]:
    await service.sync()
    params = await _form_or_query(request, "hashes", "category", "tag", "filter", "sort", "reverse", "limit", "offset")
    hashes = params.get("hashes")
    category = request.query_params.get("category")
    tag = params.get("tag") or None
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
        info = service.torrent_info(task)
        if not _match_filter(task, info, params.get("filter") or ""):
            continue
        result.append(info)
    sort_key = params.get("sort") or ""
    if sort_key:
        result.sort(key=lambda item: item.get(sort_key) or 0, reverse=_truthy(params.get("reverse")))
    offset = int(params.get("offset") or 0)
    limit = int(params.get("limit") or 0)
    if offset:
        result = result[offset:] if offset > 0 else result[:offset]
    if limit > 0:
        result = result[:limit]
    return result


@router.api_route("/torrents/properties", methods=["GET", "POST"], dependencies=[Depends(require_auth)])
async def torrents_properties(request: Request, service: DownloadService = Depends(get_service)) -> dict[str, Any]:
    params = await _form_or_query(request, "hash")
    await service.sync()
    task = service.store.get_task(params.get("hash") or "")
    if not task:
        raise HTTPException(status_code=404, detail="Not Found")
    info = service.torrent_info(task)
    return {
        "save_path": info["save_path"],
        "download_path": info.get("download_path") or "",
        "creation_date": info["added_on"],
        "piece_size": 0,
        "comment": "",
        "total_size": info["total_size"],
        "pieces_have": 0,
        "pieces_num": 0,
        "nb_connections": 0,
        "nb_connections_limit": 100,
        "total_wasted": 0,
        "share_ratio": 0,
        "addition_date": info["added_on"],
        "completion_date": info["completion_on"],
        "created_by": "XunBit",
        "dl_speed_avg": info["dlspeed"],
        "dl_speed": info["dlspeed"],
        "up_speed_avg": 0,
        "up_speed": 0,
        "eta": info["eta"],
        "last_seen": info["last_activity"],
        "peers": 0,
        "peers_total": 0,
        "seeds": 0,
        "seeds_total": 0,
        "time_elapsed": max(int(time.time()) - int(info["added_on"] or 0), 0),
        "seeding_time": 0,
        "isPrivate": False,
    }


@router.api_route("/torrents/files", methods=["GET", "POST"], dependencies=[Depends(require_auth)])
async def torrents_files(request: Request, service: DownloadService = Depends(get_service)) -> list[dict[str, Any]]:
    params = await _form_or_query(request, "hash", "indexes")
    infohash = (params.get("hash") or "").lower()
    task = service.store.get_task(infohash)
    if not task:
        raise HTTPException(status_code=404, detail="Not Found")
    files = files_of(task)
    if not files and task.get("magnet"):
        try:
            parsed = await service.xunlei.parse_url(task["magnet"])
            files = service.xunlei.flatten_files(parsed["resources"])
            service.store.update_task(infohash, files_json=json.dumps(files, ensure_ascii=False), size=sum(item["size"] for item in files))
        except Exception:
            files = []
    wanted = None
    if params.get("indexes"):
        wanted = {int(item) for item in params["indexes"].split("|") if item.strip().isdigit()}
    progress = float(task.get("progress") or 0)
    result = []
    for item in files:
        index = int(item.get("index") or 0)
        if wanted is not None and index not in wanted:
            continue
        result.append(
            {
                "index": index,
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


@router.api_route("/torrents/trackers", methods=["GET", "POST"], dependencies=[Depends(require_auth)])
async def torrents_trackers(request: Request, service: DownloadService = Depends(get_service)) -> list[dict[str, Any]]:
    params = await _form_or_query(request, "hash")
    task = service.store.get_task(params.get("hash") or "")
    if not task:
        raise HTTPException(status_code=404, detail="Not Found")
    extra = [item.strip() for item in (service.store.get_kv("add_trackers", "") or "").splitlines() if item.strip()]
    urls = trackers_of(task) + [item for item in extra if item not in trackers_of(task)]
    result = [
        {"url": "** [DHT] **", "status": 2, "tier": -1, "num_peers": 0, "num_seeds": 0, "num_leeches": 0, "num_downloaded": 0, "msg": ""},
        {"url": "** [PeX] **", "status": 2, "tier": -1, "num_peers": 0, "num_seeds": 0, "num_leeches": 0, "num_downloaded": 0, "msg": ""},
        {"url": "** [LSD] **", "status": 2, "tier": -1, "num_peers": 0, "num_seeds": 0, "num_leeches": 0, "num_downloaded": 0, "msg": ""},
    ]
    for url in urls:
        result.append(
            {
                "url": url,
                "status": 0,
                "tier": 0,
                "num_peers": 0,
                "num_seeds": 0,
                "num_leeches": 0,
                "num_downloaded": 0,
                "msg": "",
            }
        )
    return result


@router.api_route("/torrents/webseeds", methods=["GET", "POST"], dependencies=[Depends(require_auth)])
async def torrents_webseeds() -> list[Any]:
    return []


@router.api_route("/torrents/pieceStates", methods=["GET", "POST"], dependencies=[Depends(require_auth)])
async def torrents_piece_states() -> list[int]:
    return []


@router.api_route("/torrents/pieceHashes", methods=["GET", "POST"], dependencies=[Depends(require_auth)])
async def torrents_piece_hashes() -> list[str]:
    return []


@router.post("/torrents/start", dependencies=[Depends(require_auth)])
@router.post("/torrents/resume", dependencies=[Depends(require_auth)])
async def torrents_start(request: Request, service: DownloadService = Depends(get_service)) -> PlainTextResponse:
    params = await _form_or_query(request, "hashes")
    hashes = _hashes(params.get("hashes"), service)
    try:
        await service.start(hashes)
    except Exception as exc:
        if "剩余流量" in str(exc):
            return PlainTextResponse("Fails.", status_code=409)
        for infohash in hashes:
            if service.store.get_task(infohash):
                service.store.update_task(infohash, paused=0, error="")
    return _ok()


@router.post("/torrents/stop", dependencies=[Depends(require_auth)])
@router.post("/torrents/pause", dependencies=[Depends(require_auth)])
async def torrents_stop(request: Request, service: DownloadService = Depends(get_service)) -> PlainTextResponse:
    params = await _form_or_query(request, "hashes")
    hashes = _hashes(params.get("hashes"), service)
    try:
        await service.pause(hashes)
    except Exception:
        for infohash in hashes:
            task = service.store.get_task(infohash)
            if task:
                done = float(task.get("progress") or 0) >= 1
                service.store.update_task(infohash, paused=1, state="stoppedUP" if done else "stoppedDL")
    return _ok()


@router.post("/torrents/delete", dependencies=[Depends(require_auth)])
async def torrents_delete(request: Request, service: DownloadService = Depends(get_service)) -> PlainTextResponse:
    params = await _form_or_query(request, "hashes", "deleteFiles")
    hashes = _hashes(params.get("hashes"), service)
    try:
        await service.delete(hashes, _truthy(params.get("deleteFiles")))
    except Exception:
        for infohash in hashes:
            service.store.delete_task(infohash)
    return _ok()


@router.post("/torrents/recheck", dependencies=[Depends(require_auth)])
@router.post("/torrents/reannounce", dependencies=[Depends(require_auth)])
async def torrents_recheck() -> PlainTextResponse:
    return _ok()


@router.post("/torrents/filePrio", dependencies=[Depends(require_auth)])
async def torrents_file_prio(request: Request, service: DownloadService = Depends(get_service)) -> PlainTextResponse:
    params = await _form_or_query(request, "hash", "id", "priority")
    indexes = [int(item) for item in (params.get("id") or "").split("|") if item.strip().isdigit()]
    await service.set_file_priority((params.get("hash") or "").lower(), indexes, int(params.get("priority") or 0))
    return _ok()


@router.post("/torrents/renameFile", dependencies=[Depends(require_auth)])
@router.post("/torrents/renameFolder", dependencies=[Depends(require_auth)])
async def torrents_rename_file(request: Request, service: DownloadService = Depends(get_service)) -> PlainTextResponse:
    params = await _form_or_query(request, "hash", "oldPath", "newPath")
    await service.rename_file((params.get("hash") or "").lower(), params.get("oldPath") or "", params.get("newPath") or "")
    return _ok()


@router.post("/torrents/rename", dependencies=[Depends(require_auth)])
async def torrents_rename(request: Request, service: DownloadService = Depends(get_service)) -> PlainTextResponse:
    params = await _form_or_query(request, "hash", "name")
    infohash = (params.get("hash") or "").lower()
    if not service.store.get_task(infohash):
        raise HTTPException(status_code=404, detail="Not Found")
    if not params.get("name"):
        raise HTTPException(status_code=409, detail="Conflict")
    service.store.update_task(infohash, name=params["name"])
    return _ok()


@router.post("/torrents/setSavePath", dependencies=[Depends(require_auth)])
@router.post("/torrents/setDownloadPath", dependencies=[Depends(require_auth)])
async def torrents_set_save_path(request: Request, service: DownloadService = Depends(get_service)) -> PlainTextResponse:
    params = await _form_or_query(request, "hashes", "id", "path", "location")
    hashes = params.get("hashes") or params.get("id") or ""
    path = params.get("path") or params.get("location") or ""
    if not path:
        raise HTTPException(status_code=400, detail="Save path is empty")
    await service.set_save_path(_hashes(hashes, service), path)
    return _ok()


@router.post("/torrents/setLocation", dependencies=[Depends(require_auth)])
async def torrents_set_location(request: Request, service: DownloadService = Depends(get_service)) -> PlainTextResponse:
    params = await _form_or_query(request, "hashes", "location")
    if not params.get("location"):
        raise HTTPException(status_code=400, detail="Save path is empty")
    await service.set_save_path(_hashes(params.get("hashes"), service), params["location"])
    return _ok()


@router.post("/torrents/setAutoManagement", dependencies=[Depends(require_auth)])
async def torrents_set_auto_management(request: Request, service: DownloadService = Depends(get_service)) -> PlainTextResponse:
    params = await _form_or_query(request, "hashes", "enable")
    enabled = 1 if _truthy(params.get("enable")) else 0
    for infohash in _hashes(params.get("hashes"), service):
        service.store.update_task(infohash, auto_tmm=enabled)
    return _ok()


@router.post("/torrents/setCategory", dependencies=[Depends(require_auth)])
async def torrents_set_category(request: Request, service: DownloadService = Depends(get_service)) -> PlainTextResponse:
    params = await _form_or_query(request, "hashes", "category")
    category = params.get("category") or ""
    for infohash in _hashes(params.get("hashes"), service):
        service.store.update_task(infohash, category=category)
        if category:
            service.store.save_category(category)
    return _ok()


@router.post("/torrents/addTags", dependencies=[Depends(require_auth)])
async def torrents_add_tags(request: Request, service: DownloadService = Depends(get_service)) -> PlainTextResponse:
    params = await _form_or_query(request, "hashes", "tags")
    extra = [item.strip() for item in (params.get("tags") or "").split(",") if item.strip()]
    known = service.store.list_tags()
    for tag in extra:
        if tag not in known:
            known.append(tag)
    service.store.save_tags(known)
    for infohash in _hashes(params.get("hashes"), service):
        task = service.store.get_task(infohash)
        if not task:
            continue
        current = [item.strip() for item in (task.get("tags") or "").split(",") if item.strip()]
        for tag in extra:
            if tag not in current:
                current.append(tag)
        service.store.update_task(infohash, tags=",".join(current))
    return _ok()


@router.post("/torrents/removeTags", dependencies=[Depends(require_auth)])
async def torrents_remove_tags(request: Request, service: DownloadService = Depends(get_service)) -> PlainTextResponse:
    params = await _form_or_query(request, "hashes", "tags")
    removing = {item.strip() for item in (params.get("tags") or "").split(",") if item.strip()}
    hashes = _hashes(params.get("hashes"), service) if params.get("hashes") else [task["hash"] for task in service.store.list_tasks()]
    for infohash in hashes:
        task = service.store.get_task(infohash)
        if not task:
            continue
        current = [item.strip() for item in (task.get("tags") or "").split(",") if item.strip() and item.strip() not in removing]
        service.store.update_task(infohash, tags=",".join(current))
    return _ok()


@router.api_route("/torrents/tags", methods=["GET", "POST"], dependencies=[Depends(require_auth)])
async def torrents_tags(service: DownloadService = Depends(get_service)) -> list[str]:
    return service.store.list_tags()


@router.post("/torrents/createTags", dependencies=[Depends(require_auth)])
async def torrents_create_tags(request: Request, service: DownloadService = Depends(get_service)) -> PlainTextResponse:
    params = await _form_or_query(request, "tags")
    known = service.store.list_tags()
    for tag in [item.strip() for item in (params.get("tags") or "").split(",") if item.strip()]:
        if tag not in known:
            known.append(tag)
    service.store.save_tags(known)
    return _ok()


@router.post("/torrents/deleteTags", dependencies=[Depends(require_auth)])
async def torrents_delete_tags(request: Request, service: DownloadService = Depends(get_service)) -> PlainTextResponse:
    params = await _form_or_query(request, "tags")
    removing = {item.strip() for item in (params.get("tags") or "").split(",") if item.strip()}
    service.store.save_tags([tag for tag in service.store.list_tags() if tag not in removing])
    for task in service.store.list_tasks():
        current = [item.strip() for item in (task.get("tags") or "").split(",") if item.strip() and item.strip() not in removing]
        service.store.update_task(task["hash"], tags=",".join(current))
    return _ok()


@router.api_route("/torrents/categories", methods=["GET", "POST"], dependencies=[Depends(require_auth)])
async def torrents_categories(service: DownloadService = Depends(get_service)) -> dict[str, Any]:
    return service.store.list_categories()


@router.post("/torrents/createCategory", dependencies=[Depends(require_auth)])
@router.post("/torrents/editCategory", dependencies=[Depends(require_auth)])
async def torrents_create_category(request: Request, service: DownloadService = Depends(get_service)) -> PlainTextResponse:
    params = await _form_or_query(request, "category", "savePath")
    if not params.get("category"):
        raise HTTPException(status_code=400, detail="Category name is empty")
    service.store.save_category(params["category"], params.get("savePath") or "")
    return _ok()


@router.post("/torrents/removeCategories", dependencies=[Depends(require_auth)])
async def torrents_remove_categories(request: Request, service: DownloadService = Depends(get_service)) -> PlainTextResponse:
    params = await _form_or_query(request, "categories")
    for name in [item.strip() for item in (params.get("categories") or "").splitlines() if item.strip()]:
        service.store.delete_category(name)
        for task in service.store.list_tasks():
            if task.get("category") == name:
                service.store.update_task(task["hash"], category="")
    return _ok()


@router.post("/torrents/addTrackers", dependencies=[Depends(require_auth)])
async def torrents_add_trackers(request: Request, service: DownloadService = Depends(get_service)) -> PlainTextResponse:
    params = await _form_or_query(request, "hash", "urls")
    task = service.store.get_task(params.get("hash") or "")
    if not task:
        raise HTTPException(status_code=404, detail="Not Found")
    current = trackers_of(task)
    for url in [item.strip() for item in (params.get("urls") or "").splitlines() if item.strip()]:
        if url not in current:
            current.append(url)
    service.store.update_task(task["hash"], trackers_json=json.dumps(current, ensure_ascii=False))
    return _ok()


@router.post("/torrents/editTracker", dependencies=[Depends(require_auth)])
async def torrents_edit_tracker(request: Request, service: DownloadService = Depends(get_service)) -> PlainTextResponse:
    params = await _form_or_query(request, "hash", "origUrl", "newUrl")
    task = service.store.get_task(params.get("hash") or "")
    if not task:
        raise HTTPException(status_code=404, detail="Not Found")
    current = [params["newUrl"] if item == params.get("origUrl") else item for item in trackers_of(task)]
    service.store.update_task(task["hash"], trackers_json=json.dumps(current, ensure_ascii=False))
    return _ok()


@router.post("/torrents/removeTrackers", dependencies=[Depends(require_auth)])
async def torrents_remove_trackers(request: Request, service: DownloadService = Depends(get_service)) -> PlainTextResponse:
    params = await _form_or_query(request, "hash", "urls")
    task = service.store.get_task(params.get("hash") or "")
    if not task:
        raise HTTPException(status_code=404, detail="Not Found")
    removing = {item.strip() for item in (params.get("urls") or "").split("|") if item.strip()}
    current = [item for item in trackers_of(task) if item not in removing]
    service.store.update_task(task["hash"], trackers_json=json.dumps(current, ensure_ascii=False))
    return _ok()


@router.post("/torrents/addPeers", dependencies=[Depends(require_auth)])
async def torrents_add_peers() -> dict[str, Any]:
    return {}


def _set_priority(service: DownloadService, hashes: list[str], priority: int | None = None, delta: int = 0) -> None:
    for infohash in hashes:
        task = service.store.get_task(infohash)
        if not task:
            continue
        value = priority if priority is not None else max(int(task.get("priority") or 1) + delta, 1)
        service.store.update_task(infohash, priority=value)


@router.post("/torrents/increasePrio", dependencies=[Depends(require_auth)])
async def torrents_increase_prio(request: Request, service: DownloadService = Depends(get_service)) -> PlainTextResponse:
    params = await _form_or_query(request, "hashes")
    _set_priority(service, _hashes(params.get("hashes"), service), delta=1)
    return _ok()


@router.post("/torrents/decreasePrio", dependencies=[Depends(require_auth)])
async def torrents_decrease_prio(request: Request, service: DownloadService = Depends(get_service)) -> PlainTextResponse:
    params = await _form_or_query(request, "hashes")
    _set_priority(service, _hashes(params.get("hashes"), service), delta=-1)
    return _ok()


@router.post("/torrents/topPrio", dependencies=[Depends(require_auth)])
async def torrents_top_prio(request: Request, service: DownloadService = Depends(get_service)) -> PlainTextResponse:
    params = await _form_or_query(request, "hashes")
    _set_priority(service, _hashes(params.get("hashes"), service), priority=1)
    return _ok()


@router.post("/torrents/bottomPrio", dependencies=[Depends(require_auth)])
async def torrents_bottom_prio(request: Request, service: DownloadService = Depends(get_service)) -> PlainTextResponse:
    params = await _form_or_query(request, "hashes")
    _set_priority(service, _hashes(params.get("hashes"), service), priority=100)
    return _ok()


@router.api_route("/torrents/downloadLimit", methods=["GET", "POST"], dependencies=[Depends(require_auth)])
async def torrents_download_limit(request: Request, service: DownloadService = Depends(get_service)) -> dict[str, int]:
    params = await _form_or_query(request, "hashes")
    result = {}
    for infohash in _hashes(params.get("hashes"), service):
        task = service.store.get_task(infohash)
        if task:
            result[infohash] = int(task.get("dl_limit") or 0)
    return result


@router.post("/torrents/setDownloadLimit", dependencies=[Depends(require_auth)])
async def torrents_set_download_limit(request: Request, service: DownloadService = Depends(get_service)) -> PlainTextResponse:
    params = await _form_or_query(request, "hashes", "limit")
    limit = int(params.get("limit") or 0)
    for infohash in _hashes(params.get("hashes"), service):
        service.store.update_task(infohash, dl_limit=limit)
    return _ok()


@router.api_route("/torrents/uploadLimit", methods=["GET", "POST"], dependencies=[Depends(require_auth)])
async def torrents_upload_limit(request: Request, service: DownloadService = Depends(get_service)) -> dict[str, int]:
    params = await _form_or_query(request, "hashes")
    result = {}
    for infohash in _hashes(params.get("hashes"), service):
        task = service.store.get_task(infohash)
        if task:
            result[infohash] = int(task.get("up_limit") or 0)
    return result


@router.post("/torrents/setUploadLimit", dependencies=[Depends(require_auth)])
async def torrents_set_upload_limit(request: Request, service: DownloadService = Depends(get_service)) -> PlainTextResponse:
    params = await _form_or_query(request, "hashes", "limit")
    limit = int(params.get("limit") or 0)
    for infohash in _hashes(params.get("hashes"), service):
        service.store.update_task(infohash, up_limit=limit)
    return _ok()


@router.post("/torrents/setShareLimits", dependencies=[Depends(require_auth)])
async def torrents_set_share_limits(request: Request, service: DownloadService = Depends(get_service)) -> PlainTextResponse:
    params = await _form_or_query(request, "hashes", "ratioLimit", "seedingTimeLimit", "inactiveSeedingTimeLimit")
    for infohash in _hashes(params.get("hashes"), service):
        service.store.update_task(
            infohash,
            ratio_limit=float(params.get("ratioLimit") or -1),
            seeding_time_limit=int(params.get("seedingTimeLimit") or -1),
            inactive_seeding_time_limit=int(params.get("inactiveSeedingTimeLimit") or -1),
        )
    return _ok()


@router.post("/torrents/toggleSequentialDownload", dependencies=[Depends(require_auth)])
async def torrents_toggle_seq(request: Request, service: DownloadService = Depends(get_service)) -> PlainTextResponse:
    params = await _form_or_query(request, "hashes")
    for infohash in _hashes(params.get("hashes"), service):
        task = service.store.get_task(infohash)
        if task:
            service.store.update_task(infohash, seq_dl=0 if task.get("seq_dl") else 1)
    return _ok()


@router.post("/torrents/toggleFirstLastPiecePrio", dependencies=[Depends(require_auth)])
async def torrents_toggle_fl(request: Request, service: DownloadService = Depends(get_service)) -> PlainTextResponse:
    params = await _form_or_query(request, "hashes")
    for infohash in _hashes(params.get("hashes"), service):
        task = service.store.get_task(infohash)
        if task:
            service.store.update_task(infohash, f_l_piece_prio=0 if task.get("f_l_piece_prio") else 1)
    return _ok()


@router.post("/torrents/setForceStart", dependencies=[Depends(require_auth)])
async def torrents_set_force_start(request: Request, service: DownloadService = Depends(get_service)) -> PlainTextResponse:
    params = await _form_or_query(request, "hashes", "value")
    value = 1 if _truthy(params.get("value") or "true") else 0
    for infohash in _hashes(params.get("hashes"), service):
        service.store.update_task(infohash, force_start=value)
        if value:
            await service.start([infohash])
    return _ok()


@router.post("/torrents/setSuperSeeding", dependencies=[Depends(require_auth)])
async def torrents_set_super_seeding(request: Request, service: DownloadService = Depends(get_service)) -> PlainTextResponse:
    params = await _form_or_query(request, "hashes", "value")
    value = 1 if _truthy(params.get("value") or "false") else 0
    for infohash in _hashes(params.get("hashes"), service):
        service.store.update_task(infohash, super_seeding=value)
    return _ok()


@router.api_route("/transfer/info", methods=["GET", "POST"], dependencies=[Depends(require_auth)])
async def transfer_info(service: DownloadService = Depends(get_service)) -> dict[str, Any]:
    await service.sync()
    dl = sum(int(task.get("dlspeed") or 0) for task in service.store.list_tasks())
    downloaded = sum(int(task.get("completed") or 0) for task in service.store.list_tasks())
    return {
        "dl_info_speed": dl,
        "dl_info_data": downloaded,
        "up_info_speed": 0,
        "up_info_data": 0,
        "dl_rate_limit": int(service.store.get_kv("dl_limit", "0") or 0),
        "up_rate_limit": int(service.store.get_kv("up_limit", "0") or 0),
        "dht_nodes": 0,
        "connection_status": "connected",
    }


@router.api_route("/transfer/speedLimitsMode", methods=["GET", "POST"], dependencies=[Depends(require_auth)])
async def transfer_speed_mode(service: DownloadService = Depends(get_service)) -> PlainTextResponse:
    return PlainTextResponse(service.store.get_kv("alt_speed", "0"))


@router.post("/transfer/toggleSpeedLimitsMode", dependencies=[Depends(require_auth)])
async def transfer_toggle_speed(service: DownloadService = Depends(get_service)) -> PlainTextResponse:
    current = service.store.get_kv("alt_speed", "0")
    service.store.set_kv("alt_speed", "0" if current == "1" else "1")
    return _ok()


@router.api_route("/transfer/downloadLimit", methods=["GET", "POST"], dependencies=[Depends(require_auth)])
async def transfer_download_limit(service: DownloadService = Depends(get_service)) -> PlainTextResponse:
    return PlainTextResponse(service.store.get_kv("dl_limit", "0") or "0")


@router.post("/transfer/setDownloadLimit", dependencies=[Depends(require_auth)])
async def transfer_set_download_limit(request: Request, service: DownloadService = Depends(get_service)) -> PlainTextResponse:
    params = await _form_or_query(request, "limit")
    service.store.set_kv("dl_limit", str(int(params.get("limit") or 0)))
    return _ok()


@router.api_route("/transfer/uploadLimit", methods=["GET", "POST"], dependencies=[Depends(require_auth)])
async def transfer_upload_limit(service: DownloadService = Depends(get_service)) -> PlainTextResponse:
    return PlainTextResponse(service.store.get_kv("up_limit", "0") or "0")


@router.post("/transfer/setUploadLimit", dependencies=[Depends(require_auth)])
async def transfer_set_upload_limit(request: Request, service: DownloadService = Depends(get_service)) -> PlainTextResponse:
    params = await _form_or_query(request, "limit")
    service.store.set_kv("up_limit", str(int(params.get("limit") or 0)))
    return _ok()


@router.post("/transfer/banPeers", dependencies=[Depends(require_auth)])
async def transfer_ban_peers() -> PlainTextResponse:
    return _ok()


@router.api_route("/sync/maindata", methods=["GET", "POST"], dependencies=[Depends(require_auth)])
async def sync_maindata(request: Request, service: DownloadService = Depends(get_service)) -> dict[str, Any]:
    global SYNC_RID
    await service.sync()
    params = await _form_or_query(request, "rid")
    SYNC_RID += 1
    torrents = {task["hash"]: service.torrent_info(task) for task in service.store.list_tasks()}
    transfer = await transfer_info(service)
    return {
        "rid": SYNC_RID,
        "full_update": True,
        "torrents": torrents,
        "torrents_removed": [],
        "categories": service.store.list_categories(),
        "categories_removed": [],
        "tags": service.store.list_tags(),
        "tags_removed": [],
        "server_state": transfer,
    }


@router.api_route("/sync/torrentPeers", methods=["GET", "POST"], dependencies=[Depends(require_auth)])
async def sync_torrent_peers() -> dict[str, Any]:
    return {"full_update": True, "peers": {}, "peers_removed": []}


@router.api_route("/rss/items", methods=["GET", "POST"], dependencies=[Depends(require_auth)])
async def rss_items() -> dict[str, Any]:
    return {}


@router.api_route("/rss/rules", methods=["GET", "POST"], dependencies=[Depends(require_auth)])
async def rss_rules() -> dict[str, Any]:
    return {}


@router.post("/rss/addFolder", dependencies=[Depends(require_auth)])
@router.post("/rss/addFeed", dependencies=[Depends(require_auth)])
@router.post("/rss/removeItem", dependencies=[Depends(require_auth)])
@router.post("/rss/moveItem", dependencies=[Depends(require_auth)])
@router.post("/rss/markAsRead", dependencies=[Depends(require_auth)])
@router.post("/rss/refreshItem", dependencies=[Depends(require_auth)])
@router.post("/rss/setRule", dependencies=[Depends(require_auth)])
@router.post("/rss/renameRule", dependencies=[Depends(require_auth)])
@router.post("/rss/removeRule", dependencies=[Depends(require_auth)])
async def rss_mutate() -> PlainTextResponse:
    return _ok()


@router.api_route("/rss/matchingArticles", methods=["GET", "POST"], dependencies=[Depends(require_auth)])
async def rss_matching() -> dict[str, Any]:
    return {}


@router.post("/search/start", dependencies=[Depends(require_auth)])
async def search_start() -> dict[str, int]:
    return {"id": 1}


@router.post("/search/stop", dependencies=[Depends(require_auth)])
@router.post("/search/delete", dependencies=[Depends(require_auth)])
async def search_stop() -> PlainTextResponse:
    return _ok()


@router.api_route("/search/status", methods=["GET", "POST"], dependencies=[Depends(require_auth)])
async def search_status() -> list[Any]:
    return []


@router.api_route("/search/results", methods=["GET", "POST"], dependencies=[Depends(require_auth)])
async def search_results() -> dict[str, Any]:
    return {"results": [], "status": "Stopped", "total": 0}


@router.api_route("/search/plugins", methods=["GET", "POST"], dependencies=[Depends(require_auth)])
async def search_plugins() -> list[Any]:
    return []


@router.post("/search/installPlugin", dependencies=[Depends(require_auth)])
@router.post("/search/uninstallPlugin", dependencies=[Depends(require_auth)])
@router.post("/search/enablePlugin", dependencies=[Depends(require_auth)])
@router.post("/search/updatePlugins", dependencies=[Depends(require_auth)])
async def search_plugins_mutate() -> PlainTextResponse:
    return _ok()
