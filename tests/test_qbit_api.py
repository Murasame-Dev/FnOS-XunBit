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


def test_anirss_paused_torrent_flow(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("XUNBIT_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("QBIT_API_KEY", "qbt_testkeytestkeytestkey12")
    from xunbit.config import reload_settings

    reload_settings()
    app = create_app()
    headers = {"Authorization": "Bearer qbt_testkeytestkeytestkey12"}
    with TestClient(app) as client:
        version = client.post("/api/v2/app/version", headers=headers)
        assert version.status_code == 200

        files = {"torrents": ("aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa.torrent", _torrent_bytes(), "application/x-bittorrent")}
        data = {
            "savepath": "/应用文件/xunlei/downloads/番剧",
            "category": "ani-rss",
            "tags": "ani-rss,test",
            "paused": "true",
            "stopped": "true",
            "rename": "Demo S01E01",
        }
        added = client.post("/api/v2/torrents/add", headers=headers, data=data, files=files)
        assert added.status_code == 200

        info = client.get("/api/v2/torrents/info", headers=headers)
        assert info.status_code == 200
        payload = info.json()
        assert payload
        item = payload[0]
        assert item["category"] == "ani-rss"
        assert "ani-rss" in item["tags"]
        torrent_hash = item["hash"]

        listed = client.get(f"/api/v2/torrents/files?hash={torrent_hash}", headers=headers)
        assert listed.status_code == 200
        assert listed.json()[0]["name"] == "Demo"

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
