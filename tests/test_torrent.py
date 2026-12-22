from xunbit.mapping import apply_dir_maps, is_under, map_path, parse_traffic, qbit_state, to_fnos_path, to_xunlei_path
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


def test_dir_maps_convert_original_path_to_xunlei_alias() -> None:
    roots = [
        {
            "alias": "/存储空间1/团队文件/影视文件",
            "real": "/vol1/团队文件/影视文件",
            "fnos": "/vol1/团队文件/影视文件",
            "name": "/存储空间1/团队文件/影视文件",
        },
        {
            "alias": "/应用文件/xunlei/downloads",
            "real": "/var/apps/xunlei/shares/downloads",
            "fnos": "/vol1/@appshare/xunlei/downloads",
            "name": "/应用文件/xunlei/downloads",
        },
    ]
    rules = [{"original": "/vol1/团队文件/影视文件", "xunlei": "/存储空间1/团队文件/影视文件"}]
    mapped = apply_dir_maps("/vol1/团队文件/影视文件/番剧", rules)
    assert mapped == "/存储空间1/团队文件/影视文件/番剧"
    assert to_xunlei_path("/vol1/团队文件/影视文件/番剧", [], roots) == "/vol1/团队文件/影视文件/番剧"
    assert to_xunlei_path("/vol1/团队文件/影视文件/番剧", rules, roots) == "/存储空间1/团队文件/影视文件/番剧"
    assert (
        to_fnos_path(
            "/存储空间1/团队文件/影视文件/番剧",
            "/应用文件/xunlei/downloads",
            "/var/apps/xunlei/shares/downloads",
            "/vol1/@appshare/xunlei/downloads",
            roots=roots,
        )
        == "/vol1/团队文件/影视文件/番剧"
    )


def test_parse_traffic_remaining() -> None:
    traffic = parse_traffic("2147483648000", "4407657857")
    assert traffic["limit"] == 2147483648000
    assert traffic["usage"] == 4407657857
    assert traffic["remaining"] == 2147483648000 - 4407657857


def test_qbit_state_paused_local() -> None:
    assert qbit_state({"paused": 1, "submitted": 0, "error": ""}, None) == "stoppedDL"
