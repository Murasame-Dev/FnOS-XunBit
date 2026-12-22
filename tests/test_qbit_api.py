from pathlib import Path

from fastapi.testclient import TestClient

from xunbit.main import create_app
from xunbit.torrent import bencode


def _torrent_bytes() -> bytes:
    info = {
        b"name": b"Demo",
        b"piece length": 16384,
        b"pieces": b"1" * 20,
        b"length": 1024,
    }
    return bencode({b"announce": b"http://tracker.example/announce", b"info": info})


def _client(tmp_path: Path, monkeypatch) -> tuple[TestClient, dict[str, str]]:
    from conftest import write_test_config

    write_test_config(tmp_path, monkeypatch)
    app = create_app()
    headers = {"Authorization": "Bearer qbt_testkeytestkeytestkey12"}
    return TestClient(app), headers


def test_anirss_paused_torrent_flow(tmp_path: Path, monkeypatch) -> None:
    client, headers = _client(tmp_path, monkeypatch)
    with client:
        version = client.post("/api/v2/app/version", headers=headers)
        assert version.status_code == 200
        assert version.text.startswith("v")

        files = {"torrents": ("aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa.torrent", _torrent_bytes(), "application/x-bittorrent")}
        data = {
            "addToTopOfQueue": "false",
            "autoTMM": "false",
            "savepath": "/应用文件/xunlei/downloads/番剧",
            "category": "ani-rss",
            "contentLayout": "Original",
            "dlLimit": "0",
            "firstLastPiecePrio": "false",
            "rename": "Demo S01E01",
            "sequentialDownload": "false",
            "skip_checking": "false",
            "stopCondition": "None",
            "upLimit": "0",
            "useDownloadPath": "false",
            "tags": "ani-rss,test",
            "ratioLimit": "-1",
            "seedingTimeLimit": "-1",
            "inactiveSeedingTimeLimit": "-1",
            "paused": "true",
            "stopped": "true",
        }
        added = client.post("/api/v2/torrents/add", headers=headers, data=data, files=files)
        assert added.status_code == 200
        assert added.text == "Ok."

        info = client.get("/api/v2/torrents/info", headers=headers)
        assert info.status_code == 200
        payload = info.json()
        assert payload
        item = payload[0]
        assert item["category"] == "ani-rss"
        assert "ani-rss" in item["tags"]
        assert item["save_path"]
        assert "completed" in item
        assert "size" in item
        assert item["state"] in {"stoppedDL", "metaDL", "downloading"}
        torrent_hash = item["hash"]

        listed = client.get(f"/api/v2/torrents/files?hash={torrent_hash}", headers=headers)
        assert listed.status_code == 200
        file_item = listed.json()[0]
        assert file_item["name"] == "Demo"
        assert "index" in file_item
        assert "priority" in file_item
        assert "size" in file_item

        prio = client.post(
            "/api/v2/torrents/filePrio",
            headers=headers,
            data={"hash": torrent_hash, "id": "0", "priority": "0"},
        )
        assert prio.status_code == 200

        renamed = client.post(
            "/api/v2/torrents/renameFile",
            headers=headers,
            data={"hash": torrent_hash, "oldPath": "Demo", "newPath": "Demo S01E01.mkv"},
        )
        assert renamed.status_code == 200
        names = [entry["name"] for entry in client.get(f"/api/v2/torrents/files?hash={torrent_hash}", headers=headers).json()]
        assert "Demo S01E01.mkv" in names

        started = client.post("/api/v2/torrents/start", headers=headers, data={"hashes": torrent_hash})
        assert started.status_code == 200

        tagged = client.post(
            "/api/v2/torrents/addTags",
            headers=headers,
            data={"hashes": torrent_hash, "tags": "ani-rss-wait-rename"},
        )
        assert tagged.status_code == 200

        prefs = client.get("/api/v2/app/preferences", headers=headers)
        assert prefs.status_code == 200
        body = prefs.json()
        body["add_trackers"] = "udp://tracker.example:80/announce"
        body["add_trackers_enabled"] = True
        saved = client.post("/api/v2/app/setPreferences", headers=headers, data={"json": __import__("json").dumps(body)})
        assert saved.status_code == 200
        again = client.get("/api/v2/app/preferences", headers=headers).json()
        assert "tracker.example" in again["add_trackers"]
        assert again["add_trackers_enabled"] is True

        auto = client.post(
            "/api/v2/torrents/setAutoManagement",
            headers=headers,
            data={"hashes": torrent_hash, "enable": "false"},
        )
        assert auto.status_code == 200
        moved = client.post(
            "/api/v2/torrents/setSavePath",
            headers=headers,
            data={"id": torrent_hash, "path": "/应用文件/xunlei/downloads/新路径"},
        )
        assert moved.status_code == 200
        after = client.get("/api/v2/torrents/info", headers=headers).json()[0]
        assert after["save_path"] == "/应用文件/xunlei/downloads/新路径"

        deleted = client.post(
            "/api/v2/torrents/delete",
            headers=headers,
            data={"hashes": torrent_hash, "deleteFiles": "false"},
        )
        assert deleted.status_code == 200
        assert client.get("/api/v2/torrents/info", headers=headers).json() == []


def test_qbit_compat_endpoints(tmp_path: Path, monkeypatch) -> None:
    client, headers = _client(tmp_path, monkeypatch)
    with client:
        login = client.post("/api/v2/auth/login", data={"username": "admin", "password": "adminadmin"})
        assert login.status_code == 200
        assert login.text == "Ok."

        for path in (
            "/api/v2/app/webapiVersion",
            "/api/v2/app/buildInfo",
            "/api/v2/app/defaultSavePath",
            "/api/v2/transfer/info",
            "/api/v2/torrents/categories",
            "/api/v2/torrents/tags",
            "/api/v2/sync/maindata",
            "/api/v2/log/main",
            "/api/v2/rss/items",
            "/api/v2/search/plugins",
        ):
            response = client.get(path, headers=headers)
            assert response.status_code == 200, path

        created = client.post(
            "/api/v2/torrents/createCategory",
            headers=headers,
            data={"category": "ani-rss", "savePath": "/应用文件/xunlei/downloads"},
        )
        assert created.status_code == 200
        cats = client.get("/api/v2/torrents/categories", headers=headers).json()
        assert "ani-rss" in cats


def test_temp_download_path_keeps_final_save_path(tmp_path: Path, monkeypatch) -> None:
    from conftest import write_test_config

    write_test_config(
        tmp_path,
        monkeypatch,
        temp_path_enabled=True,
        temp_path="/应用文件/xunlei/downloads/incomplete",
    )
    app = create_app()
    headers = {"Authorization": "Bearer qbt_testkeytestkeytestkey12"}
    with TestClient(app) as client:
        prefs = client.get("/api/v2/app/preferences", headers=headers).json()
        assert prefs["temp_path_enabled"] is True
        assert prefs["temp_path"] == "/应用文件/xunlei/downloads/incomplete"

        files = {"torrents": ("cccccccccccccccccccccccccccccccccccccccc.torrent", _torrent_bytes(), "application/x-bittorrent")}
        added = client.post(
            "/api/v2/torrents/add",
            headers=headers,
            data={
                "savepath": "/应用文件/xunlei/downloads/番剧",
                "useDownloadPath": "true",
                "paused": "true",
                "stopped": "true",
            },
            files=files,
        )
        assert added.status_code == 200
        item = client.get("/api/v2/torrents/info", headers=headers).json()[0]
        assert item["save_path"] == "/应用文件/xunlei/downloads/番剧"
        assert item["download_path"] == "/应用文件/xunlei/downloads/incomplete"
