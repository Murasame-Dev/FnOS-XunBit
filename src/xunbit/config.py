from __future__ import annotations

import json
import os
import secrets
from functools import lru_cache
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field


def _default_api_key() -> str:
    return "qbt_" + secrets.token_hex(14)


def config_path() -> Path:
    override = os.environ.get("XUNBIT_CONFIG", "").strip()
    if override:
        return Path(override)
    return Path("config.json")


class Settings(BaseModel):
    xunbit_host: str = "0.0.0.0"
    xunbit_port: int = 8080
    xunbit_data_dir: Path = Path("./data")

    fnos_url: str = "http://127.0.0.1:5666"
    fnos_user: str = ""
    fnos_pass: str = ""
    fnos_otp: str = ""
    fnos_twofa: bool = False
    fnos_totp_secret: str = ""

    qbit_user: str = "admin"
    qbit_pass: str = "adminadmin"
    qbit_api_key: str = Field(default_factory=_default_api_key)

    default_save_path: str = "/应用文件/xunlei/downloads"
    path_map_from: str = ""
    path_map_to: str = ""

    @property
    def db_path(self) -> Path:
        return self.xunbit_data_dir / "xunbit.db"

    @property
    def torrent_dir(self) -> Path:
        return self.xunbit_data_dir / "torrents"


def _read_config_file(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"{path} must contain a JSON object")
    return data


def save_settings(settings: Settings, path: Path | None = None) -> Path:
    target = path or config_path()
    payload = settings.model_dump(mode="json")
    payload.pop("fnos_otp", None)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return target


@lru_cache
def get_settings() -> Settings:
    path = config_path()
    settings = Settings.model_validate(_read_config_file(path))
    if not path.exists():
        save_settings(settings, path)
    settings.xunbit_data_dir.mkdir(parents=True, exist_ok=True)
    settings.torrent_dir.mkdir(parents=True, exist_ok=True)
    return settings


def reload_settings() -> Settings:
    get_settings.cache_clear()
    return get_settings()
