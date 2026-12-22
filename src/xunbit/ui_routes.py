from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

from fastapi import APIRouter, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from xunbit.config import Settings, get_settings, reload_settings
from xunbit.fnos.client import FnosError, OTP_RE, parse_totp_secret
from xunbit.service import DownloadService
from xunbit.store import files_of, renames_of

router = APIRouter(prefix="/api/ui")


class SettingsPayload(BaseModel):
    fnos_url: str
    fnos_user: str
    fnos_pass: str = ""
    fnos_twofa: bool = False
    fnos_totp_secret: str = ""
    qbit_user: str
    qbit_pass: str
    qbit_api_key: str
    default_save_path: str
    path_map_from: str = ""
    path_map_to: str = ""


class TwoFAPayload(BaseModel):
    code: str
    trust_device: bool = True


def _service(request: Request) -> DownloadService:
    return request.app.state.service


def _env_value(value: object) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    text = "" if value is None else str(value)
    if any(ch in text for ch in " \t#\"'\\$"):
        return json.dumps(text, ensure_ascii=False)
    return text


def _write_env(settings: Settings) -> None:
    env_path = Path(".env")
    lines = [
        f"XUNBIT_HOST={_env_value(settings.xunbit_host)}",
        f"XUNBIT_PORT={_env_value(settings.xunbit_port)}",
        f"XUNBIT_DATA_DIR={_env_value(settings.xunbit_data_dir.as_posix())}",
        f"FNOS_URL={_env_value(settings.fnos_url)}",
        f"FNOS_USER={_env_value(settings.fnos_user)}",
        f"FNOS_PASS={_env_value(settings.fnos_pass)}",
        f"FNOS_TWOFA={_env_value(settings.fnos_twofa)}",
        f"FNOS_TOTP_SECRET={_env_value(settings.fnos_totp_secret)}",
        f"QBIT_USER={_env_value(settings.qbit_user)}",
        f"QBIT_PASS={_env_value(settings.qbit_pass)}",
        f"QBIT_API_KEY={_env_value(settings.qbit_api_key)}",
        f"DEFAULT_SAVE_PATH={_env_value(settings.default_save_path)}",
        f"PATH_MAP_FROM={_env_value(settings.path_map_from)}",
        f"PATH_MAP_TO={_env_value(settings.path_map_to)}",
        "",
    ]
    env_path.write_text("\n".join(lines), encoding="utf-8")


@router.get("/status")
async def ui_status(request: Request) -> dict[str, Any]:
    service = _service(request)
    status = await service.status()
    status["qbit_api_key"] = service.settings.qbit_api_key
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
        "qbit_user": settings.qbit_user,
        "qbit_pass": settings.qbit_pass,
        "qbit_api_key": settings.qbit_api_key,
        "default_save_path": settings.default_save_path,
        "path_map_from": settings.path_map_from,
        "path_map_to": settings.path_map_to,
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
            "qbit_pass": payload.qbit_pass,
            "qbit_api_key": payload.qbit_api_key or current.qbit_api_key,
            "default_save_path": payload.default_save_path,
            "path_map_from": payload.path_map_from,
            "path_map_to": payload.path_map_to,
        }
    )
    if payload.fnos_pass:
        data["fnos_pass"] = payload.fnos_pass
    if payload.fnos_totp_secret.strip():
        data["fnos_totp_secret"] = parse_totp_secret(payload.fnos_totp_secret)
    data["fnos_otp"] = ""
    settings = Settings(**data)
    _write_env(settings)
    reload_settings()
    _service(request).apply_settings(get_settings())
    return await ui_settings(request)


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
    status["qbit_api_key"] = service.settings.qbit_api_key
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
                    last_status["qbit_api_key"] = service.settings.qbit_api_key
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
