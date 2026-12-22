import json
from pathlib import Path

from fastapi.testclient import TestClient

from xunbit.main import create_app
from xunbit.security import is_hashed, verify_secret


def test_setup_login_and_hashed_secrets(tmp_path: Path, monkeypatch) -> None:
    from conftest import write_test_config

    path = write_test_config(
        tmp_path,
        monkeypatch,
        ui_user="",
        ui_pass="",
        setup_complete=False,
    )
    app = create_app()
    with TestClient(app) as client:
        blocked = client.get("/api/ui/status")
        assert blocked.status_code == 403

        setup = client.post(
            "/api/ui/setup",
            json={
                "ui_user": "admin",
                "ui_pass": "secret-pass",
            },
        )
        assert setup.status_code == 200
        assert "qbit_api_key" not in setup.json()

        stored = json.loads(path.read_text(encoding="utf-8"))
        assert is_hashed(stored["ui_pass"])
        assert is_hashed(stored["qbit_pass"])
        assert is_hashed(stored["qbit_api_key"])
        assert "secret-pass" not in path.read_text(encoding="utf-8")
        assert verify_secret("adminadmin", stored["qbit_pass"])

        version = client.post(
            "/api/v2/app/version",
            headers={"Authorization": "Bearer qbt_testkeytestkeytestkey12"},
        )
        assert version.status_code == 200

        client.post("/api/ui/logout")
        denied = client.get("/api/ui/settings")
        assert denied.status_code == 401

        bad = client.post("/api/ui/login", json={"username": "admin", "password": "wrong"})
        assert bad.status_code == 401

        ok = client.post("/api/ui/login", json={"username": "admin", "password": "secret-pass"})
        assert ok.status_code == 200
        settings = client.get("/api/ui/settings")
        assert settings.status_code == 200
        body = settings.json()
        assert "qbit_api_key" not in body
        assert body["qbit_api_key_set"] is True
        assert body["ui_pass_set"] is True
