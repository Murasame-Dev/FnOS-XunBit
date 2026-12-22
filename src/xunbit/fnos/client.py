from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import json
import os
import re
import struct
import time
import uuid
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

import websockets
from cryptography.hazmat.primitives import padding, serialization
from cryptography.hazmat.primitives.asymmetric import padding as asym_padding
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

OTP_RE = re.compile(r"^\d{6}$")
DEVICE_NAME = "XunBit"
DEVICE_TYPE = "Browser"


class FnosError(RuntimeError):
    pass


class FnosTwoFARequired(FnosError):
    def __init__(self, message: str = "需要两步验证码") -> None:
        super().__init__(message)


class FnosTwoFASetupRequired(FnosError):
    def __init__(self, message: str = "请先在飞牛网页完成两步验证绑定") -> None:
        super().__init__(message)


def _reqid() -> str:
    return f"{int(time.time() * 1000)}{uuid.uuid4().hex[:12]}"


def generate_did() -> str:
    timestamp = base64.b32encode(str(int(time.time() * 1000)).encode()).decode()
    part_a = base64.b32encode(os.urandom(8)).decode()[:15]
    part_b = base64.b32encode(os.urandom(8)).decode()[:15]
    return f"{timestamp}-{part_a}-{part_b}".lower().replace("=", "")


def parse_totp_secret(value: str) -> str:
    text = value.strip().replace(" ", "")
    if not text:
        return ""
    if text.lower().startswith("otpauth://"):
        secret = (parse_qs(urlparse(text).query).get("secret") or [""])[0]
        return secret.replace(" ", "").replace("-", "").upper()
    return text.replace("-", "").upper()


def totp_code(secret: str, for_time: float | None = None) -> str:
    parsed = parse_totp_secret(secret)
    if not parsed:
        raise FnosError("两步验证密钥为空")
    pad = "=" * ((8 - len(parsed) % 8) % 8)
    try:
        key = base64.b32decode(parsed + pad, casefold=True)
    except Exception as exc:
        raise FnosError("两步验证密钥无效") from exc
    counter = int((time.time() if for_time is None else for_time) // 30)
    digest = hmac.new(key, struct.pack(">Q", counter), hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    code = (struct.unpack(">I", digest[offset : offset + 4])[0] & 0x7FFFFFFF) % 1_000_000
    return f"{code:06d}"


def is_final_login_success(data: dict[str, Any]) -> bool:
    return (
        data.get("result") == "succ"
        and bool(data.get("token"))
        and bool(data.get("secret"))
    )


def is_twofa_challenge(data: dict[str, Any]) -> bool:
    return (
        data.get("result") == "succ"
        and data.get("isBindTwofaSecret") is True
        and data.get("isTrustedDevice") is False
        and bool(data.get("accessToken"))
        and not data.get("token")
        and not data.get("secret")
    )


def is_twofa_setup_challenge(data: dict[str, Any]) -> bool:
    return (
        data.get("result") == "succ"
        and data.get("isTwofaEnforced") is True
        and data.get("isBindTwofaSecret") is False
        and bool(data.get("accessToken"))
        and not data.get("token")
        and not data.get("secret")
    )


def _pkcs7_pad(data: bytes) -> bytes:
    padder = padding.PKCS7(128).padder()
    return padder.update(data) + padder.finalize()


def _pkcs7_unpad(data: bytes) -> bytes:
    unpadder = padding.PKCS7(128).unpadder()
    return unpadder.update(data) + unpadder.finalize()


def _aes_encrypt(key: bytes, iv: bytes, plain: bytes) -> bytes:
    encryptor = Cipher(algorithms.AES(key), modes.CBC(iv)).encryptor()
    return encryptor.update(_pkcs7_pad(plain)) + encryptor.finalize()


def _aes_decrypt(key: bytes, iv: bytes, data: bytes) -> bytes:
    decryptor = Cipher(algorithms.AES(key), modes.CBC(iv)).decryptor()
    return _pkcs7_unpad(decryptor.update(data) + decryptor.finalize())


class FnosClient:
    def __init__(
        self,
        base_url: str,
        username: str,
        password: str,
        *,
        session_path: Path | None = None,
        otp: str = "",
        totp_secret: str = "",
    ) -> None:
        parsed = urlparse(base_url)
        self.base_url = base_url.rstrip("/")
        self.host = parsed.hostname or "127.0.0.1"
        self.port = parsed.port or (443 if parsed.scheme == "https" else 80)
        self.username = username
        self.password = password
        self.session_path = Path(session_path) if session_path else None
        self._otp = otp.strip()
        self._totp_secret = parse_totp_secret(totp_secret)
        self.token: str | None = None
        self.long_token: str | None = None
        self.secret: bytes | None = None
        self.did = generate_did()
        self.twofa_required = False
        self.twofa_setup_required = False
        self._pending_ws: Any = None
        self._pending_pub: Any = None
        self._pending_si: str | None = None
        self._pending_access: str | None = None
        self._pending_ping: asyncio.Task[Any] | None = None
        self._lock = asyncio.Lock()
        self._auth_cooldown_until = 0.0
        self._auth_cooldown_error = ""
        self._restore_did()

    @property
    def ws_url(self) -> str:
        scheme = "wss" if self.base_url.startswith("https") else "ws"
        return f"{scheme}://{self.host}:{self.port}/websocket?type=main"

    async def ensure_login(self) -> str:
        async with self._lock:
            await self._ensure_session()
            return self._require_token()

    async def relogin(self) -> str:
        async with self._lock:
            self.token = None
            self.secret = None
            await self._ensure_session(force_password=True)
            return self._require_token()

    async def submit_twofa_code(self, code: str, trust_device: bool = True) -> str:
        async with self._lock:
            await self._submit_twofa_unlocked(code, trust_device)
            return self._require_token()

    def reset_auth(self) -> None:
        self.token = None
        self.long_token = None
        self.secret = None
        self.twofa_required = False
        self.twofa_setup_required = False
        self._pending_access = None
        self._pending_si = None
        self._pending_pub = None
        self._auth_cooldown_until = 0.0
        self._auth_cooldown_error = ""
        self._save_session(tokens=False)

    async def close(self) -> None:
        await self._close_pending()

    async def request(self, req: str, payload: dict[str, Any] | None = None, timeout: float = 15) -> dict[str, Any]:
        await self.ensure_login()
        try:
            return await self._signed_call(req, payload or {}, timeout)
        except FnosError as exc:
            if "135168" in str(exc) or "token" in str(exc).lower():
                await self.relogin()
                return await self._signed_call(req, payload or {}, timeout)
            raise

    async def request_all(self, req: str, payload: dict[str, Any] | None = None, timeout: float = 20) -> list[dict[str, Any]]:
        await self.ensure_login()
        try:
            return await self._signed_call_all(req, payload or {}, timeout)
        except FnosError as exc:
            if "135168" in str(exc) or "token" in str(exc).lower():
                await self.relogin()
                return await self._signed_call_all(req, payload or {}, timeout)
            raise

    async def _ensure_session(self, force_password: bool = False) -> None:
        if self.token and self.secret and not force_password:
            return
        if self.twofa_required and self._pending_ws is not None and not force_password:
            code = self._next_otp()
            if code:
                await self._submit_twofa_unlocked(code, True)
            return
        if not force_password and await self._resume_session():
            return
        await self._password_login()
        if self.twofa_required:
            code = self._next_otp()
            if code:
                await self._submit_twofa_unlocked(code, True)

    def _next_otp(self) -> str:
        if self._otp:
            code = self._otp
            self._otp = ""
            return code
        if self._totp_secret:
            return totp_code(self._totp_secret)
        return ""

    def _require_token(self) -> str:
        if self.token and self.secret:
            return self.token
        if self.twofa_setup_required:
            raise FnosTwoFASetupRequired()
        if self.twofa_required:
            raise FnosTwoFARequired()
        raise FnosError("fnOS login failed")

    async def _password_login(self) -> None:
        if not self.username or not self.password:
            raise FnosError("fnOS username or password is empty")
        now = time.time()
        if now < self._auth_cooldown_until:
            raise FnosError(self._auth_cooldown_error or "fnOS login failed")
        await self._close_pending()
        self.twofa_required = False
        self.twofa_setup_required = False
        ws = await websockets.connect(
            self.ws_url,
            additional_headers={"Origin": self.base_url},
            max_size=10 * 1024 * 1024,
        )
        try:
            hello = await self._plain(ws, "util.crypto.getRSAPub")
            public_key = serialization.load_pem_public_key(hello["pub"].encode())
            aes_key = os.urandom(32)
            iv = os.urandom(16)
            login_payload = {
                "reqid": _reqid(),
                "user": self.username,
                "password": self.password,
                "stay": True,
                "deviceType": DEVICE_TYPE,
                "deviceName": DEVICE_NAME,
                "did": self.did,
                "req": "user.login",
                "si": hello["si"],
            }
            await ws.send(json.dumps(self._encrypt_frame(public_key, aes_key, iv, login_payload)))
            response = await self._recv_for(ws, login_payload["reqid"])
            if is_final_login_success(response):
                self._auth_cooldown_until = 0.0
                self._auth_cooldown_error = ""
                self._apply_final(response, aes_key, iv)
                await ws.close()
                return
            if is_twofa_challenge(response):
                self.twofa_required = True
                self._pending_ws = ws
                self._pending_pub = public_key
                self._pending_si = hello["si"]
                self._pending_access = str(response["accessToken"])
                self._pending_ping = asyncio.create_task(self._ping_pending())
                return
            if is_twofa_setup_challenge(response):
                self.twofa_setup_required = True
                await ws.close()
                return
            await ws.close()
            errno = response.get("errno")
            error = FnosError(f"fnOS login failed: {errno or response}")
            if errno == 131072:
                self._auth_cooldown_until = time.time() + 300
                self._auth_cooldown_error = str(error)
            raise error
        except Exception:
            if ws is not self._pending_ws:
                try:
                    await ws.close()
                except Exception:
                    pass
            raise

    async def _submit_twofa_unlocked(self, code: str, trust_device: bool) -> None:
        code = code.strip()
        if not OTP_RE.fullmatch(code):
            raise FnosError("验证码必须是 6 位数字")
        if self.twofa_setup_required:
            raise FnosTwoFASetupRequired()
        if not self.twofa_required or self._pending_ws is None or not self._pending_access:
            await self._password_login()
            if self.token:
                return
            if self.twofa_setup_required:
                raise FnosTwoFASetupRequired()
            if not self.twofa_required or self._pending_ws is None or not self._pending_access:
                raise FnosError("没有待完成的两步验证登录")
        ws = self._pending_ws
        aes_key = os.urandom(32)
        iv = os.urandom(16)
        payload = {
            "reqid": _reqid(),
            "code": code,
            "isTrustedDevice": trust_device,
            "accessToken": self._pending_access,
            "stay": 1,
            "deviceName": DEVICE_NAME,
            "deviceType": DEVICE_TYPE,
            "did": self.did,
            "req": "user.2fa.loginVerify",
            "si": self._pending_si,
        }
        await ws.send(json.dumps(self._encrypt_frame(self._pending_pub, aes_key, iv, payload)))
        response = await self._recv_for(ws, payload["reqid"])
        if response.get("result") == "fail" or response.get("errno"):
            errno = response.get("errno")
            if errno == 102570109:
                await self._close_pending()
                self.twofa_required = False
                raise FnosError("两步验证已过期，请重新登录后再提交验证码")
            raise FnosError("验证码不对或过期了，请重试")
        if not is_final_login_success(response):
            raise FnosError("验证码不对或过期了，请重试")
        self._apply_final(response, aes_key, iv)
        await self._close_pending()

    async def _resume_session(self) -> bool:
        stored = self._read_session()
        if not stored:
            return False
        token = stored.get("token") or ""
        secret = stored.get("secret") or ""
        if not token or not secret:
            return False
        try:
            self.token = token
            self.long_token = stored.get("long_token") or stored.get("longToken") or None
            self.secret = base64.b64decode(secret)
            await self._signed_call("user.isAdmin", {}, timeout=8)
            return True
        except Exception:
            self.token = None
            self.secret = None
            return False

    def _apply_final(self, response: dict[str, Any], aes_key: bytes, iv: bytes) -> None:
        secret_raw = _aes_decrypt(aes_key, iv, base64.b64decode(response["secret"]))
        self.token = str(response["token"])
        self.long_token = response.get("longToken")
        self.secret = secret_raw
        self.twofa_required = False
        self.twofa_setup_required = False
        self._pending_access = None
        self._save_session(tokens=True)

    def _encrypt_frame(self, public_key: Any, aes_key: bytes, iv: bytes, payload: dict[str, Any]) -> dict[str, str]:
        return {
            "req": "encrypted",
            "reqid": payload["reqid"],
            "iv": base64.b64encode(iv).decode(),
            "rsa": base64.b64encode(public_key.encrypt(aes_key, asym_padding.PKCS1v15())).decode(),
            "aes": base64.b64encode(
                _aes_encrypt(aes_key, iv, json.dumps(payload, separators=(",", ":")).encode())
            ).decode(),
        }

    async def _open_signed(self, timeout: float) -> Any:
        if not self.secret or not self.token:
            raise FnosError("fnOS session is not ready")
        ws = await websockets.connect(
            self.ws_url,
            additional_headers={"Origin": self.base_url},
            max_size=10 * 1024 * 1024,
        )
        try:
            hello = await self._plain(ws, "util.crypto.getRSAPub")
            auth_id = _reqid()
            auth_payload = {
                "reqid": auth_id,
                "req": "user.authToken",
                "token": self.token,
                "si": hello["si"],
                "main": True,
            }
            await self._send_signed(ws, auth_payload)
            auth_resp = await self._recv_for(ws, auth_id, timeout)
            if auth_resp.get("result") != "succ":
                if auth_resp.get("errno") == 135168 and self.long_token:
                    await self._token_login(ws, hello["si"], timeout)
                else:
                    raise FnosError(f"fnOS authToken failed: {auth_resp}")
            return ws
        except Exception:
            try:
                await ws.close()
            except Exception:
                pass
            raise

    async def _signed_call(self, req: str, payload: dict[str, Any], timeout: float) -> dict[str, Any]:
        packets = await self._signed_call_all(req, payload, timeout)
        return packets[-1] if packets else {}

    async def _signed_call_all(self, req: str, payload: dict[str, Any], timeout: float) -> list[dict[str, Any]]:
        ws = await self._open_signed(timeout)
        try:
            req_id = _reqid()
            message = {"reqid": req_id, "req": req, **payload}
            await self._send_signed(ws, message)
            packets: list[dict[str, Any]] = []
            deadline = time.time() + timeout
            while time.time() < deadline:
                raw = await asyncio.wait_for(ws.recv(), timeout=timeout)
                data = json.loads(raw)
                if data.get("reqid") != req_id:
                    continue
                packets.append(data)
                if data.get("result") in {"succ", "fail"}:
                    break
            if not packets:
                raise FnosError(f"timeout waiting for {req}")
            last = packets[-1]
            if last.get("result") == "fail":
                raise FnosError(f"{req} failed: {last.get('errno')} {last.get('errmsg') or ''}".strip())
            return packets
        finally:
            try:
                await ws.close()
            except Exception:
                pass

    async def _token_login(self, ws: Any, si: str, timeout: float) -> None:
        if not self.long_token or not self.secret:
            raise FnosError("fnOS longToken is missing")
        req_id = _reqid()
        payload = {
            "reqid": req_id,
            "req": "user.tokenLogin",
            "deviceType": DEVICE_TYPE,
            "deviceName": DEVICE_NAME,
            "did": self.did,
            "si": si,
            "token": self.long_token,
        }
        await self._send_signed(ws, payload)
        response = await self._recv_for(ws, req_id, timeout)
        if response.get("result") == "fail" or not response.get("token"):
            raise FnosError(f"fnOS tokenLogin failed: {response}")
        self.token = str(response["token"])
        if response.get("longToken"):
            self.long_token = response["longToken"]
        self._save_session(tokens=True)

    async def _send_signed(self, ws: Any, payload: dict[str, Any]) -> None:
        if not self.secret:
            raise FnosError("fnOS session is not ready")
        body = json.dumps(payload, separators=(",", ":"))
        signature = base64.b64encode(hmac.new(self.secret, body.encode(), hashlib.sha256).digest()).decode()
        await ws.send(signature + body)

    async def _plain(self, ws: Any, req: str) -> dict[str, Any]:
        req_id = _reqid()
        await ws.send(json.dumps({"reqid": req_id, "req": req}))
        response = await self._recv_for(ws, req_id)
        if response.get("result") != "succ":
            raise FnosError(f"{req} failed: {response}")
        return response

    async def _recv_for(self, ws: Any, req_id: str, timeout: float = 15) -> dict[str, Any]:
        deadline = time.time() + timeout
        while time.time() < deadline:
            raw = await asyncio.wait_for(ws.recv(), timeout=timeout)
            data = json.loads(raw)
            if data.get("reqid") == req_id:
                return data
        raise FnosError(f"timeout waiting for {req_id}")

    async def _ping_pending(self) -> None:
        while self._pending_ws is not None:
            await asyncio.sleep(20)
            ws = self._pending_ws
            if ws is None:
                return
            try:
                await ws.send(json.dumps({"req": "ping"}))
            except Exception:
                return

    async def _close_pending(self) -> None:
        task = self._pending_ping
        ws = self._pending_ws
        self._pending_ping = None
        self._pending_ws = None
        self._pending_pub = None
        self._pending_si = None
        if task is not None:
            task.cancel()
            try:
                await task
            except (asyncio.CancelledError, Exception):
                pass
        if ws is not None:
            try:
                await ws.close()
            except Exception:
                pass

    def _restore_did(self) -> None:
        stored = self._read_session()
        if stored and stored.get("did"):
            self.did = str(stored["did"])
            return
        self._save_session(tokens=False)

    def _read_session(self) -> dict[str, Any] | None:
        if not self.session_path or not self.session_path.exists():
            return None
        try:
            data = json.loads(self.session_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return None
        if data.get("username") != self.username or data.get("base_url") != self.base_url:
            return None
        return data

    def _save_session(self, *, tokens: bool) -> None:
        if not self.session_path:
            return
        payload: dict[str, Any] = {
            "username": self.username,
            "base_url": self.base_url,
            "did": self.did,
        }
        if tokens and self.token and self.secret:
            payload["token"] = self.token
            payload["long_token"] = self.long_token or ""
            payload["secret"] = base64.b64encode(self.secret).decode()
        self.session_path.parent.mkdir(parents=True, exist_ok=True)
        self.session_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
