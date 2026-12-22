from __future__ import annotations

import asyncio
import json
from typing import Any

from fastapi import APIRouter, File, Form, HTTPException, Request, Response, UploadFile
from fastapi.responses import PlainTextResponse, StreamingResponse
from pydantic import BaseModel

from xunbit.auth import (
    clear_session_cookie,
    complete_setup,
    session_payload,
    set_session_cookie,
)

from xunbit.config import Settings, get_settings, reload_settings, save_settings
from xunbit.eventlog import clear_logs, dump_text, info as log_info, list_logs
from xunbit.fnos.client import FnosError, OTP_RE, parse_totp_secret
from xunbit.security import hash_secret, new_api_key, verify_secret
from xunbit.service import DownloadService
from xunbit.store import files_of, renames_of

router = APIRouter(prefix="/api/ui")


class SettingsPayload(BaseModel):
    fnos_url: str
    fnos_user: str
    fnos_pass: str = ""
    fnos_twofa: bool = False
    fnos_totp_secret: str = ""
    ui_user: str = ""
    ui_pass: str = ""
    qbit_user: str
    qbit_pass: str = ""
    qbit_api_key: str = ""
    default_save_path: str
    temp_path_enabled: bool = False
    temp_path: str = ""
    path_map_from: str = ""
    path_map_to: str = ""
    dir_maps: list[dict[str, str]] = []
    traffic_limit_enabled: bool = False
    traffic_threshold_gb: float = 1.0


class SetupPayload(BaseModel):
    ui_user: str
    ui_pass: str


class LoginPayload(BaseModel):
    username: str
    password: str


class TwoFAPayload(BaseModel):
    code: str
    trust_device: bool = True


def _service(request: Request) -> DownloadService:
    return request.app.state.service


@router.get("/setup")
async def ui_setup_status() -> dict[str, Any]:
    settings = get_settings()
    return {
        "setup_complete": settings.setup_complete,
    }


@router.post("/setup")
async def ui_setup(payload: SetupPayload, request: Request, response: Response) -> dict[str, Any]:
    settings = complete_setup(payload.model_dump())
    _service(request).apply_settings(settings)
    set_session_cookie(response, settings.ui_user)
    return {
        "setup_complete": True,
        "authenticated": True,
        "ui_user": settings.ui_user,
    }


@router.get("/session")
async def ui_session(request: Request) -> dict[str, Any]:
    return session_payload(request)


@router.post("/login")
async def ui_login(payload: LoginPayload, response: Response) -> dict[str, Any]:
    settings = get_settings()
    if not settings.setup_complete:
        raise HTTPException(status_code=403, detail="请先完成初次启动引导")
    if payload.username != settings.ui_user or not verify_secret(payload.password, settings.ui_pass):
        raise HTTPException(status_code=401, detail="账号或密码不正确")
    set_session_cookie(response, settings.ui_user)
    return {"authenticated": True, "ui_user": settings.ui_user}


@router.post("/logout")
async def ui_logout(request: Request, response: Response) -> dict[str, str]:
    clear_session_cookie(request, response)
    return {"status": "ok"}


@router.get("/status")
async def ui_status(request: Request) -> dict[str, Any]:
    service = _service(request)
    status = await service.status()
    status["listen"] = f"{service.settings.xunbit_host}:{service.settings.xunbit_port}"
    return status


@router.get("/settings")
async def ui_settings(request: Request) -> dict[str, Any]:
    settings = _service(request).settings
    return {
        "fnos_url": settings.fnos_url,
        "fnos_user": settings.fnos_user,
        "fnos_pass_set": bool(settings.fnos_pass),
        "fnos_twofa": settings.fnos_twofa,
        "fnos_totp_secret_set": bool(settings.fnos_totp_secret),
        "ui_user": settings.ui_user,
        "ui_pass_set": bool(settings.ui_pass),
        "qbit_user": settings.qbit_user,
        "qbit_pass_set": bool(settings.qbit_pass),
        "qbit_api_key_set": bool(settings.qbit_api_key),
        "default_save_path": settings.default_save_path,
        "temp_path_enabled": settings.temp_path_enabled,
        "temp_path": settings.temp_path,
        "path_map_from": settings.path_map_from,
        "path_map_to": settings.path_map_to,
        "dir_maps": settings.dir_maps,
        "traffic_limit_enabled": settings.traffic_limit_enabled,
        "traffic_threshold_gb": settings.traffic_threshold_gb,
        "port": settings.xunbit_port,
    }


@router.post("/settings")
async def ui_save_settings(payload: SettingsPayload, request: Request) -> dict[str, Any]:
    current = get_settings()
    data = current.model_dump()
    data.update(
        {
            "fnos_url": payload.fnos_url,
            "fnos_user": payload.fnos_user,
            "fnos_twofa": payload.fnos_twofa,
            "qbit_user": payload.qbit_user,
            "default_save_path": payload.default_save_path,
            "temp_path_enabled": payload.temp_path_enabled,
            "temp_path": payload.temp_path,
            "path_map_from": payload.path_map_from,
            "path_map_to": payload.path_map_to,
            "dir_maps": [
                {
                    "original": str(item.get("original") or "").strip(),
                    "xunlei": str(item.get("xunlei") or "").strip(),
                }
                for item in payload.dir_maps
                if str(item.get("original") or "").strip() and str(item.get("xunlei") or "").strip()
            ],
            "traffic_limit_enabled": payload.traffic_limit_enabled,
            "traffic_threshold_gb": max(float(payload.traffic_threshold_gb or 0), 0),
        }
    )
    if payload.fnos_pass:
        data["fnos_pass"] = payload.fnos_pass
    if payload.fnos_totp_secret.strip():
        data["fnos_totp_secret"] = parse_totp_secret(payload.fnos_totp_secret)
    if payload.ui_user.strip():
        data["ui_user"] = payload.ui_user.strip()
    if payload.ui_pass:
        data["ui_pass"] = hash_secret(payload.ui_pass)
    if payload.qbit_pass:
        data["qbit_pass"] = hash_secret(payload.qbit_pass)
    issued_key = ""
    if payload.qbit_api_key.strip():
        issued_key = payload.qbit_api_key.strip()
        if not issued_key.startswith("qbt_"):
            raise HTTPException(status_code=400, detail="ApiKey 必须以 qbt_ 开头")
        data["qbit_api_key"] = hash_secret(issued_key)
    data["fnos_otp"] = ""
    settings = Settings(**data)
    save_settings(settings)
    reload_settings()
    _service(request).apply_settings(get_settings())
    log_info("settings", "设置已保存", dir_maps=get_settings().dir_maps)
    result = await ui_settings(request)
    if issued_key:
        result["qbit_api_key"] = issued_key
    return result


@router.post("/apikey")
async def ui_rotate_apikey(request: Request) -> dict[str, str]:
    settings = get_settings()
    api_key = new_api_key()
    settings.qbit_api_key = hash_secret(api_key)
    save_settings(settings)
    reload_settings()
    _service(request).apply_settings(get_settings())
    return {"qbit_api_key": api_key}


@router.post("/2fa/verify")
async def ui_2fa_verify(payload: TwoFAPayload, request: Request) -> dict[str, Any]:
    code = payload.code.strip()
    if not OTP_RE.fullmatch(code):
        raise HTTPException(status_code=400, detail="验证码必须是 6 位数字")
    try:
        await _service(request).submit_twofa_code(code, payload.trust_device)
    except FnosError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return await ui_status(request)


def _serialize_tasks(service: DownloadService) -> list[dict[str, Any]]:
    result = []
    for task in service.store.list_tasks():
        info = service.torrent_info(task)
        info["files"] = files_of(task)
        info["renames"] = renames_of(task)
        info["paused_local"] = bool(task.get("paused"))
        info["submitted"] = bool(task.get("submitted"))
        info["error"] = task.get("error") or ""
        info["rename_pending"] = bool(renames_of(task)) and float(task.get("progress") or 0) < 1
        result.append(info)
    return result


async def _snapshot(request: Request) -> dict[str, Any]:
    service = _service(request)
    status = await service.status()
    status["listen"] = f"{service.settings.xunbit_host}:{service.settings.xunbit_port}"
    await service.sync()
    return {"status": status, "tasks": _serialize_tasks(service)}


@router.get("/tasks")
async def ui_tasks(request: Request) -> list[dict[str, Any]]:
    service = _service(request)
    await service.sync()
    return _serialize_tasks(service)


@router.get("/stream")
async def ui_stream(request: Request) -> StreamingResponse:
    async def events():
        last_status: dict[str, Any] | None = None
        ticks = 0
        while True:
            if await request.is_disconnected():
                break
            try:
                service = _service(request)
                if last_status is None or ticks % 4 == 0:
                    last_status = await service.status()
                    last_status["listen"] = f"{service.settings.xunbit_host}:{service.settings.xunbit_port}"
                await service.sync()
                payload = {"status": last_status, "tasks": _serialize_tasks(service)}
                yield f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"
            except Exception as exc:
                yield f"data: {json.dumps({'error': str(exc)}, ensure_ascii=False)}\n\n"
            ticks += 1
            await asyncio.sleep(1.5)

    return StreamingResponse(
        events(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@router.post("/tasks/add")
async def ui_add_task(
    request: Request,
    urls: str = Form(""),
    savepath: str = Form(""),
    category: str = Form(""),
    tags: str = Form(""),
    paused: str = Form("false"),
    torrent: UploadFile | None = File(None),
) -> dict[str, Any]:
    service = _service(request)
    hashes: list[str] = []
    is_paused = paused.lower() in {"1", "true", "yes", "on"}
    save_path = savepath or service.settings.default_save_path
    if torrent is not None:
        data = await torrent.read()
        if data:
            hashes.append(
                await service.add_torrent_bytes(
                    data,
                    filename=torrent.filename or "",
                    save_path=save_path,
                    category=category,
                    tags=tags,
                    paused=is_paused,
                )
            )
    for url in [line.strip() for line in urls.splitlines() if line.strip()]:
        hashes.append(
            await service.add_url(
                url,
                save_path=save_path,
                category=category,
                tags=tags,
                paused=is_paused,
            )
        )
    if not hashes:
        raise HTTPException(status_code=400, detail="请提供磁力链或种子文件")
    return {"hashes": hashes}


@router.post("/tasks/{infohash}/start")
async def ui_start(infohash: str, request: Request) -> dict[str, str]:
    await _service(request).start([infohash.lower()])
    return {"status": "ok"}


@router.post("/tasks/{infohash}/pause")
async def ui_pause(infohash: str, request: Request) -> dict[str, str]:
    await _service(request).pause([infohash.lower()])
    return {"status": "ok"}


@router.post("/tasks/{infohash}/delete")
async def ui_delete(infohash: str, request: Request, delete_files: bool = False) -> dict[str, str]:
    await _service(request).delete([infohash.lower()], delete_files)
    return {"status": "ok"}


@router.post("/dir-maps/sniff")
async def ui_sniff_dir_maps(request: Request) -> dict[str, Any]:
    try:
        maps = await _service(request).sniff_dir_maps()
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return {"dir_maps": maps, "saved": False}


@router.get("/logs")
async def ui_logs(limit: int = 300, source: str = "", level: str = "") -> dict[str, Any]:
    return {"items": list_logs(limit=max(1, min(limit, 2000)), source=source, level=level)}


@router.get("/logs/download")
async def ui_logs_download() -> PlainTextResponse:
    return PlainTextResponse(
        dump_text(),
        headers={"Content-Disposition": "attachment; filename=xunbit.log"},
        media_type="text/plain; charset=utf-8",
    )


@router.post("/logs/clear")
async def ui_logs_clear() -> dict[str, str]:
    clear_logs()
    log_info("app", "日志已清空")
    return {"status": "ok"}
