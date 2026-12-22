from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import quote, unquote, urlencode


class BencodeError(ValueError):
    pass


def bdecode(data: bytes, index: int = 0) -> tuple[Any, int]:
    if index >= len(data):
        raise BencodeError("unexpected end of data")
    token = data[index : index + 1]
    if token == b"i":
        end = data.index(b"e", index)
        return int(data[index + 1 : end]), end + 1
    if token == b"l":
        index += 1
        items: list[Any] = []
        while data[index : index + 1] != b"e":
            item, index = bdecode(data, index)
            items.append(item)
        return items, index + 1
    if token == b"d":
        index += 1
        mapping: dict[bytes, Any] = {}
        while data[index : index + 1] != b"e":
            key, index = bdecode(data, index)
            if not isinstance(key, bytes):
                raise BencodeError("dictionary key must be bytes")
            value, index = bdecode(data, index)
            mapping[key] = value
        return mapping, index + 1
    if token.isdigit():
        colon = data.index(b":", index)
        length = int(data[index:colon])
        start = colon + 1
        end = start + length
        return data[start:end], end
    raise BencodeError(f"invalid token at {index}")


def bencode(value: Any) -> bytes:
    if isinstance(value, int):
        return b"i" + str(value).encode() + b"e"
    if isinstance(value, bytes):
        return str(len(value)).encode() + b":" + value
    if isinstance(value, str):
        encoded = value.encode()
        return str(len(encoded)).encode() + b":" + encoded
    if isinstance(value, list):
        return b"l" + b"".join(bencode(item) for item in value) + b"e"
    if isinstance(value, dict):
        items = []
        for key in sorted(value):
            raw_key = key if isinstance(key, bytes) else str(key).encode()
            items.append(bencode(raw_key) + bencode(value[key]))
        return b"d" + b"".join(items) + b"e"
    raise BencodeError(f"unsupported type: {type(value)!r}")


def _as_text(value: Any) -> str:
    if isinstance(value, bytes):
        return value.decode("utf-8", "replace")
    return str(value)


@dataclass
class TorrentFile:
    index: int
    name: str
    size: int
    priority: int = 1


@dataclass
class TorrentMeta:
    infohash: str
    name: str
    size: int
    files: list[TorrentFile] = field(default_factory=list)
    trackers: list[str] = field(default_factory=list)
    magnet: str = ""


def parse_torrent(data: bytes) -> TorrentMeta:
    decoded, _ = bdecode(data)
    if not isinstance(decoded, dict) or b"info" not in decoded:
        raise BencodeError("torrent missing info dictionary")
    info = decoded[b"info"]
    infohash = hashlib.sha1(bencode(info)).hexdigest()
    name = _as_text(info.get(b"name", b"unnamed"))
    files: list[TorrentFile] = []
    if b"files" in info:
        for index, item in enumerate(info[b"files"]):
            parts = [_as_text(part) for part in item.get(b"path", [])]
            files.append(
                TorrentFile(
                    index=index,
                    name="/".join([name, *parts]) if parts else name,
                    size=int(item.get(b"length", 0)),
                )
            )
        size = sum(item.size for item in files)
    else:
        size = int(info.get(b"length", 0))
        files.append(TorrentFile(index=0, name=name, size=size))

    trackers: list[str] = []
    announce = decoded.get(b"announce")
    if announce:
        trackers.append(_as_text(announce))
    for tier in decoded.get(b"announce-list", []) or []:
        for tracker in tier:
            text = _as_text(tracker)
            if text not in trackers:
                trackers.append(text)

    magnet = build_magnet(infohash, name, trackers)
    return TorrentMeta(
        infohash=infohash,
        name=name,
        size=size,
        files=files,
        trackers=trackers,
        magnet=magnet,
    )


_BTIH_RE = re.compile(r"xt=urn:btih:([0-9a-fA-F]{40}|[2-7A-Za-z]{32})", re.I)


def hash_from_magnet(magnet: str) -> str | None:
    match = _BTIH_RE.search(unquote(magnet))
    if not match:
        return None
    value = match.group(1)
    if len(value) == 40:
        return value.lower()
    return _base32_to_hex(value)


def _base32_to_hex(value: str) -> str:
    alphabet = "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567"
    bits = ""
    for char in value.upper():
        bits += f"{alphabet.index(char):05b}"
    raw = int(bits[:160], 2).to_bytes(20, "big")
    return raw.hex()


def build_magnet(infohash: str, name: str = "", trackers: list[str] | None = None) -> str:
    parts = [f"xt=urn:btih:{infohash}"]
    if name:
        parts.append("dn=" + quote(name))
    for tracker in trackers or []:
        parts.append("tr=" + quote(tracker, safe=""))
    return "magnet:?" + "&".join(parts)


def magnet_from_hash(infohash: str) -> str:
    return f"magnet:?xt=urn:btih:{infohash.lower()}"
