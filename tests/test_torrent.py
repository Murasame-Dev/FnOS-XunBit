from xunbit.mapping import is_under, map_path, qbit_state, to_fnos_path
from xunbit.torrent import bencode, build_magnet, hash_from_magnet, parse_torrent


def _sample_torrent() -> bytes:
    info = {
        b"name": b"Sintel",
        b"piece length": 16384,
        b"pieces": b"0" * 20,
        b"files": [
            {b"length": 1652, b"path": [b"Sintel.de.srt"]},
            {b"length": 129241752, b"path": [b"Sintel.mp4"]},
        ],
    }
    payload = {
        b"announce": b"http://tracker.example/announce",
        b"info": info,
    }
    return bencode(payload)


def test_parse_torrent_hash_and_magnet() -> None:
    meta = parse_torrent(_sample_torrent())
    assert len(meta.infohash) == 40
    assert meta.name == "Sintel"
    assert len(meta.files) == 2
    assert meta.files[1].name.endswith("Sintel.mp4")
    assert meta.magnet.startswith("magnet:?xt=urn:btih:")
    assert hash_from_magnet(meta.magnet) == meta.infohash


def test_build_magnet_roundtrip() -> None:
    magnet = build_magnet("08ada5a7a6183aae1e09d831df6748d566095a10", "Sintel")
    assert hash_from_magnet(magnet) == "08ada5a7a6183aae1e09d831df6748d566095a10"


def test_map_path_prefix() -> None:
    mapped = map_path("/Media/番剧/Show/Season 1", "/Media", "/应用文件/xunlei/downloads")
    assert mapped == "/应用文件/xunlei/downloads/番剧/Show/Season 1"


def test_to_fnos_path_from_xunlei_alias() -> None:
    mapped = to_fnos_path(
        "/应用文件/xunlei/downloads/incomplete/Show",
        "/应用文件/xunlei/downloads",
        "/var/apps/xunlei/shares/downloads",
        "/vol1/@appshare/xunlei/downloads",
    )
    assert mapped == "/vol1/@appshare/xunlei/downloads/incomplete/Show"
    assert is_under(mapped, "/vol1/@appshare/xunlei/downloads")
    assert to_fnos_path("/vol1/1001/番剧", "/应用文件/xunlei/downloads", "/var/apps/xunlei/shares/downloads", "/vol1/@appshare/xunlei/downloads") == "/vol1/1001/番剧"


def test_qbit_state_paused_local() -> None:
    assert qbit_state({"paused": 1, "submitted": 0, "error": ""}, None) == "stoppedDL"
