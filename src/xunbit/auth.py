from __future__ import annotations

import secrets
from typing import Any

from fastapi import HTTPException, Request, Response

from xunbit.config import Settings, get_settings, reload_settings, save_settings
from xunbit.security import hash_secret, new_api_key, verify_secret

UI_SESSIONS: dict[str, str] = {}
COOKIE_NAME = "XUNBIT_SID"
PUBLIC_UI_PATHS = {
    "/api/ui/setup",
    "/api/ui/login",
    "/api/ui/logout",
    "/api/ui/session",
}


def session_user(request: Request) -> str:
    sid = request.cookies.get(COOKIE_NAME) or ""
    return UI_SESSIONS.get(sid, "")


def is_ui_authenticated(request: Request) -> bool:
    return bool(session_user(request))


def require_ui_auth(request: Request) -> None:
    settings = get_settings()
    if not settings.setup_complete:
        raise HTTPException(status_code=403, detail="请先完成初次启动引导")
    if not is_ui_authenticated(request):
        raise HTTPException(status_code=401, detail="请先登录")


def set_session_cookie(response: Response, username: str) -> None:
    sid = secrets.token_hex(16)
    UI_SESSIONS[sid] = username
    response.set_cookie(COOKIE_NAME, sid, httponly=True, samesite="lax", path="/")


def clear_session_cookie(request: Request, response: Response) -> None:
    sid = request.cookies.get(COOKIE_NAME) or ""
    UI_SESSIONS.pop(sid, None)
    response.delete_cookie(COOKIE_NAME, path="/")


def session_payload(request: Request) -> dict[str, Any]:
    settings = get_settings()
    user = session_user(request)
    return {
        "setup_complete": settings.setup_complete,
        "authenticated": bool(user) and settings.setup_complete,
        "ui_user": user or settings.ui_user,
    }


def complete_setup(payload: dict[str, Any]) -> Settings:
    settings = get_settings()
    if settings.setup_complete:
        raise HTTPException(status_code=409, detail="已经完成过初次配置")
    ui_user = str(payload.get("ui_user") or "").strip()
    ui_pass = str(payload.get("ui_pass") or "")
    if not ui_user or not ui_pass:
        raise HTTPException(status_code=400, detail="请填写管理台账号和密码")
    settings.ui_user = ui_user
    settings.ui_pass = hash_secret(ui_pass)
    if not settings.qbit_api_key:
        settings.qbit_api_key = hash_secret(new_api_key())
    settings.setup_complete = True
    save_settings(settings)
    reload_settings()
    return get_settings()
