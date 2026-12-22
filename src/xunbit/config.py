from __future__ import annotations

import secrets
from functools import lru_cache
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


def _default_api_key() -> str:
    return "qbt_" + secrets.token_hex(14)


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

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


@lru_cache
def get_settings() -> Settings:
    settings = Settings()
    settings.xunbit_data_dir.mkdir(parents=True, exist_ok=True)
    settings.torrent_dir.mkdir(parents=True, exist_ok=True)
    return settings


def reload_settings() -> Settings:
    get_settings.cache_clear()
    return get_settings()
