import asyncio
import base64
import json
from pathlib import Path

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import padding as asym_padding
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient

from xunbit.fnos.client import (
    FnosClient,
    FnosError,
    FnosTwoFARequired,
    FnosTwoFASetupRequired,
    _aes_decrypt,
    _aes_encrypt,
    generate_did,
    is_final_login_success,
    is_twofa_challenge,
    is_twofa_setup_challenge,
    parse_totp_secret,
    totp_code,
)
from xunbit.main import create_app


def test_classify_login_responses() -> None:
    assert is_final_login_success({"result": "succ", "token": "t", "secret": "s"})
    assert is_final_login_success({"result": "succ", "token": "t", "secret": "s", "longToken": "l"})
    assert is_twofa_challenge(
        {
            "result": "succ",
            "accessToken": "a",
            "isBindTwofaSecret": True,
            "isTrustedDevice": False,
        }
    )
    assert is_twofa_setup_challenge(
        {
            "result": "succ",
            "accessToken": "a",
            "isTwofaEnforced": True,
            "isBindTwofaSecret": False,
        }
    )
    assert not is_twofa_challenge({"result": "succ", "token": "t", "secret": "s", "accessToken": "a"})
    assert not is_final_login_success({"result": "succ", "accessToken": "a", "isBindTwofaSecret": True})


def test_parse_totp_secret_prefers_key() -> None:
    secret = "JBSWY3DPEHPK3PXP"
    uri = (
        "otpauth://totp/fnOS:demo@example?algorithm=SHA1&digits=6"
        f"&issuer=fnOS&period=30&secret={secret}"
    )
    assert parse_totp_secret(secret) == secret
    assert parse_totp_secret(uri) == secret
    assert totp_code(secret) == totp_code(uri)


def test_generate_did_shape() -> None:
    did = generate_did()
    parts = did.split("-")
    assert len(parts) == 3
    assert did == did.lower()
    assert "=" not in did


class FakeWS:
    def __init__(self, private_key, *, mode: str = "twofa", code: str = "123456") -> None:
        self.private = private_key
        self.mode = mode
        self.code = code
        self.sent: list[str] = []
        self.queue: asyncio.Queue[dict] = asyncio.Queue()
        self.closed = False
        self.pub_pem = private_key.public_key().public_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PublicFormat.SubjectPublicKeyInfo,
        ).decode()

    async def send(self, raw: str) -> None:
        self.sent.append(raw)
        if not raw.startswith("{"):
            return
        data = json.loads(raw)
        req = data.get("req")
        if req == "ping":
            return
        if req == "util.crypto.getRSAPub":
            await self.queue.put(
                {"result": "succ", "pub": self.pub_pem, "si": "si-test", "reqid": data["reqid"]}
            )
            return
        if req != "encrypted":
            return
        aes_key = self.private.decrypt(base64.b64decode(data["rsa"]), asym_padding.PKCS1v15())
        iv = base64.b64decode(data["iv"])
        payload = json.loads(_aes_decrypt(aes_key, iv, base64.b64decode(data["aes"])))
        inner = payload.get("req")
        if inner == "user.login":
            if self.mode == "final":
                await self.queue.put(self._final(payload["reqid"], aes_key, iv))
            elif self.mode == "setup":
                await self.queue.put(
                    {
                        "result": "succ",
                        "reqid": payload["reqid"],
                        "accessToken": "access-setup",
                        "isTwofaEnforced": True,
                        "isBindTwofaSecret": False,
                    }
                )
            else:
                await self.queue.put(
                    {
                        "result": "succ",
                        "reqid": payload["reqid"],
                        "accessToken": "access-bound",
                        "isBindTwofaSecret": True,
                        "isTrustedDevice": False,
                    }
                )
            return
        if inner == "user.2fa.loginVerify":
            if payload.get("code") != self.code:
                await self.queue.put({"result": "fail", "errno": 135168, "reqid": payload["reqid"]})
                return
            await self.queue.put(self._final(payload["reqid"], aes_key, iv, long_token=False))

    async def recv(self) -> str:
        return json.dumps(await self.queue.get())

    async def close(self) -> None:
        self.closed = True

    def _final(self, reqid: str, aes_key: bytes, iv: bytes, long_token: bool = True) -> dict:
        payload = {
            "result": "succ",
            "reqid": reqid,
            "token": "fnos-token",
            "secret": base64.b64encode(_aes_encrypt(aes_key, iv, b"unit-test-secret-bytes")).decode(),
        }
        if long_token:
            payload["longToken"] = "fnos-long"
        return payload


@pytest.fixture
def rsa_key():
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


def _patch_connect(monkeypatch, fake: FakeWS) -> None:
    async def connect(*args, **kwargs):
        return fake

    monkeypatch.setattr("xunbit.fnos.client.websockets.connect", connect)


@pytest.mark.asyncio
async def test_twofa_challenge_and_verify(tmp_path: Path, monkeypatch, rsa_key) -> None:
    fake = FakeWS(rsa_key, mode="twofa", code="583213")
    _patch_connect(monkeypatch, fake)
    client = FnosClient(
        "http://127.0.0.1:5666",
        "Lsrl",
        "secret",
        session_path=tmp_path / "fnos_session.json",
    )
    with pytest.raises(FnosTwoFARequired):
        await client.ensure_login()
    assert client.twofa_required
    assert client._pending_access == "access-bound"

    with pytest.raises(FnosError, match="6 位"):
        await client.submit_twofa_code("12")
    assert client.twofa_required

    with pytest.raises(FnosError, match="请重试"):
        await client.submit_twofa_code("000000")
    assert client.twofa_required

    token = await client.submit_twofa_code("583213", trust_device=True)
    assert token == "fnos-token"
    assert client.secret == b"unit-test-secret-bytes"
    assert client.long_token is None
    stored = json.loads((tmp_path / "fnos_session.json").read_text(encoding="utf-8"))
    assert stored["token"] == "fnos-token"
    assert stored["did"] == client.did
    await client.close()


@pytest.mark.asyncio
async def test_twofa_setup_required(tmp_path: Path, monkeypatch, rsa_key) -> None:
    fake = FakeWS(rsa_key, mode="setup")
    _patch_connect(monkeypatch, fake)
    client = FnosClient("http://127.0.0.1:5666", "Lsrl", "secret", session_path=tmp_path / "sess.json")
    with pytest.raises(FnosTwoFASetupRequired):
        await client.ensure_login()
    assert client.twofa_setup_required
    await client.close()


@pytest.mark.asyncio
async def test_non_twofa_login_and_session_resume(tmp_path: Path, monkeypatch, rsa_key) -> None:
    fake = FakeWS(rsa_key, mode="final")
    _patch_connect(monkeypatch, fake)
    session = tmp_path / "sess.json"
    client = FnosClient("http://127.0.0.1:5666", "Murasame", "secret", session_path=session)
    token = await client.ensure_login()
    assert token == "fnos-token"
    assert client.long_token == "fnos-long"
    await client.close()

    resumed = FnosClient("http://127.0.0.1:5666", "Murasame", "secret", session_path=session)
    assert resumed.did == client.did
    resumed.token = "fnos-token"
    resumed.secret = b"unit-test-secret-bytes"
    resumed.reset_auth()
    stored = json.loads(session.read_text(encoding="utf-8"))
    assert stored["did"] == client.did
    assert "token" not in stored


def test_verify_endpoint_rejects_short_code(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("XUNBIT_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("QBIT_API_KEY", "qbt_testkeytestkeytestkey12")
    monkeypatch.setenv("FNOS_USER", "")
    monkeypatch.setenv("FNOS_PASS", "")
    from xunbit.config import reload_settings

    reload_settings()
    app = create_app()
    with TestClient(app) as client:
        response = client.post("/api/ui/2fa/verify", json={"code": "12"})
        assert response.status_code == 400
        assert "6 位" in response.text

        listed = client.get("/api/ui/settings")
        assert listed.status_code == 200
        payload = listed.json()
        assert "fnos_twofa" in payload
        assert "fnos_totp_secret_set" in payload
        assert "fnos_totp_secret" not in payload
