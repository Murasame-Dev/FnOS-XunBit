import json
from pathlib import Path


def write_test_config(tmp_path: Path, monkeypatch, **overrides) -> Path:
    payload = {
        "xunbit_host": "127.0.0.1",
        "xunbit_port": 8080,
        "xunbit_data_dir": str(tmp_path),
        "fnos_url": "http://127.0.0.1:5666",
        "fnos_user": "",
        "fnos_pass": "",
        "fnos_twofa": False,
        "fnos_totp_secret": "",
        "ui_user": "admin",
        "ui_pass": "adminadmin",
        "setup_complete": True,
        "qbit_user": "admin",
        "qbit_pass": "adminadmin",
        "qbit_api_key": "qbt_testkeytestkeytestkey12",
        "default_save_path": "/应用文件/xunlei/downloads",
        "temp_path_enabled": False,
        "temp_path": "",
        "path_map_from": "",
        "path_map_to": "",
        "dir_maps": [],
        "traffic_limit_enabled": False,
        "traffic_threshold_gb": 1,
    }
    payload.update(overrides)
    path = tmp_path / "config.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    monkeypatch.setenv("XUNBIT_CONFIG", str(path))
    from xunbit.config import reload_settings

    reload_settings()
    return path


def login_ui(client) -> None:
    response = client.post("/api/ui/login", json={"username": "admin", "password": "adminadmin"})
    assert response.status_code == 200
