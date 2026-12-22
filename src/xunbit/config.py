from __future__ import annotations

import json
import os
from functools import lru_cache
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from xunbit.security import ensure_hashed, new_api_key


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

    ui_user: str = ""
    ui_pass: str = ""
    setup_complete: bool = False

    qbit_user: str = "admin"
    qbit_pass: str = "adminadmin"
    qbit_api_key: str = Field(default_factory=new_api_key)

    default_save_path: str = "/应用文件/xunlei/downloads"
    temp_path_enabled: bool = False
    temp_path: str = ""
    path_map_from: str = ""
    path_map_to: str = ""
    dir_maps: list[dict[str, str]] = Field(default_factory=list)
    traffic_limit_enabled: bool = False
    traffic_threshold_gb: float = 1.0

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


def hash_settings_secrets(settings: Settings) -> Settings:
    settings.ui_pass = ensure_hashed(settings.ui_pass)
    settings.qbit_pass = ensure_hashed(settings.qbit_pass)
    settings.qbit_api_key = ensure_hashed(settings.qbit_api_key)
    if settings.ui_user and settings.ui_pass:
        settings.setup_complete = True
    return settings


def save_settings(settings: Settings, path: Path | None = None) -> Path:
    hash_settings_secrets(settings)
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
    before = (settings.ui_pass, settings.qbit_pass, settings.qbit_api_key, settings.setup_complete)
    hash_settings_secrets(settings)
    after = (settings.ui_pass, settings.qbit_pass, settings.qbit_api_key, settings.setup_complete)
    if not path.exists() or before != after:
        save_settings(settings, path)
    settings.xunbit_data_dir.mkdir(parents=True, exist_ok=True)
    settings.torrent_dir.mkdir(parents=True, exist_ok=True)
    return settings


def reload_settings() -> Settings:
    get_settings.cache_clear()
    return get_settings()
