"""Loads secrets from .env and rules from config.yaml."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from zoneinfo import ZoneInfo

import yaml

try:
    from dotenv import load_dotenv
except ImportError:  # optional
    def load_dotenv(*_a, **_k):  # type: ignore[misc]
        return False

VERSION = "1.1.0"


def _ids(name: str) -> set[int]:
    return {int(x) for x in os.getenv(name, "").replace(" ", "").split(",") if x.strip().lstrip("-").isdigit()}


def _int_or_none(value: str | None) -> int | None:
    value = (value or "").strip()
    return int(value) if value.lstrip("-").isdigit() else None


@dataclass
class Settings:
    token: str
    group_chat_id: int
    admin_log_chat_id: int | None
    owner_ids: set[int]
    config_admin_ids: set[int]
    alert_user_ids: set[int]
    safe_browsing_key: str
    dashboard_token: str
    dashboard_host: str
    dashboard_port: int
    db_path: str
    config_path: str
    log_level: str
    api_base: str = "https://api.telegram.org"
    cfg: dict = field(default_factory=dict)

    def get(self, dotted: str, default=None):
        node = self.cfg
        for part in dotted.split("."):
            if not isinstance(node, dict) or part not in node:
                return default
            node = node[part]
        if node is None:
            return default
        if dotted == "rules" and isinstance(node, str):
            return node.replace("{group}", str(self.get("group.name", "Our Community")))
        return node

    @property
    def tz(self) -> ZoneInfo:
        return ZoneInfo(self.get("group.timezone", "Africa/Lagos"))

    @property
    def group_name(self) -> str:
        return self.get("group.name", "Our Community")

    def reload(self) -> None:
        self.cfg = read_yaml(self.config_path)


def read_yaml(path: str) -> dict:
    with open(path, encoding="utf-8") as fh:
        return yaml.safe_load(fh) or {}


def load_settings() -> Settings:
    load_dotenv()
    token = os.getenv("BOT_TOKEN", "").strip()
    if not token:
        raise SystemExit("BOT_TOKEN is missing. Copy .env.example to .env and fill it in.")
    group = _int_or_none(os.getenv("GROUP_CHAT_ID"))
    if group is None:
        raise SystemExit("GROUP_CHAT_ID is missing. Add the bot to the group and send /id there.")

    owners = _ids("OWNER_IDS")
    db_path = os.getenv("DB_PATH", "data/korrectbot.db")
    Path(db_path).parent.mkdir(parents=True, exist_ok=True)
    config_path = os.getenv("CONFIG_PATH", "config.yaml")

    return Settings(
        token=token,
        group_chat_id=group,
        admin_log_chat_id=_int_or_none(os.getenv("ADMIN_LOG_CHAT_ID")),
        owner_ids=owners,
        config_admin_ids=_ids("CONFIG_ADMIN_IDS"),
        alert_user_ids=_ids("ALERT_USER_IDS") or set(owners),
        safe_browsing_key=os.getenv("SAFE_BROWSING_API_KEY", "").strip(),
        dashboard_token=os.getenv("DASHBOARD_TOKEN", "").strip(),
        dashboard_host=os.getenv("DASHBOARD_HOST", "0.0.0.0"),
        dashboard_port=int(os.getenv("DASHBOARD_PORT", "8080") or 8080),
        db_path=db_path,
        config_path=config_path,
        log_level=os.getenv("LOG_LEVEL", "INFO"),
        api_base=(os.getenv("TELEGRAM_API_BASE", "") or "https://api.telegram.org").rstrip("/"),
        cfg=read_yaml(config_path),
    )
