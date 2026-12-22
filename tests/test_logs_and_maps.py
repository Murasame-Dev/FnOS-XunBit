from pathlib import Path

from fastapi.testclient import TestClient

from xunbit.eventlog import configure, info, list_logs
from xunbit.main import create_app


def test_dir_maps_roundtrip_and_logs(tmp_path: Path, monkeypatch) -> None:
    from conftest import login_ui, write_test_config

    write_test_config(tmp_path, monkeypatch)
    configure(tmp_path)
    info("mapping", "测试映射日志", original="/vol1/a", xunlei="/存储空间1/a")
    app = create_app()
    with TestClient(app) as client:
        login_ui(client)
        saved = client.post(
            "/api/ui/settings",
            json={
                "fnos_url": "http://127.0.0.1:5666",
                "fnos_user": "",
                "qbit_user": "admin",
                "default_save_path": "/应用文件/xunlei/downloads",
                "dir_maps": [
                    {
                        "original": "/vol1/团队文件/影视文件",
                        "xunlei": "/存储空间1/团队文件/影视文件",
                    }
                ],
            },
        )
        assert saved.status_code == 200
        assert saved.json()["dir_maps"][0]["xunlei"] == "/存储空间1/团队文件/影视文件"

        sniffed = client.post("/api/ui/dir-maps/sniff")
        assert sniffed.status_code in {200, 502}
        settings_after = client.get("/api/ui/settings").json()
        assert settings_after["dir_maps"][0]["xunlei"] == "/存储空间1/团队文件/影视文件"

        logs = client.get("/api/ui/logs?source=mapping")
        assert logs.status_code == 200
        messages = [item["message"] for item in logs.json()["items"]]
        assert "测试映射日志" in messages
        assert list_logs(source="mapping")
