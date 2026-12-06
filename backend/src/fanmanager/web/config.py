"""Application configuration."""
from __future__ import annotations

from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    app_name: str = "FanManager"
    version: str = "0.1.0"
    host: str = "0.0.0.0"
    port: int = 8095
    db_path: str = "/var/lib/fanmanager/fanmanager.db"
    ctrl_socket: str = "/run/fanmanager/ctrl.sock"
    jwt_secret: str = "change-me-in-production"
    jwt_algorithm: str = "HS256"
    admin_username: str = "admin"
    admin_password_hash: str = ""   # set with fanmanager-passwd
    static_dir: str = ""  # absolute path to built frontend; empty = dev fallback
    sim_mode: bool = False
    sim_fixture_dir: str = ""
    log_level: str = "INFO"

    class Config:
        env_prefix = "FANMANAGER_"
        env_file = "/etc/fanmanager/config.env"
        extra = "ignore"