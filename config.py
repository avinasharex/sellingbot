from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Optional
from zoneinfo import ZoneInfo

from dotenv import load_dotenv


@dataclass(frozen=True)
class Config:
    bot_token: str
    owner_id: int
    default_log_channel_id: Optional[int]
    default_public_log_channel_id: Optional[int]
    default_public_log_url: str
    force_sub_channel_ids: tuple[str, ...]
    force_sub_invite_link: str
    database_path: Path
    timezone_name: str
    timezone: ZoneInfo
    log_level: str
    bot_name: str


def _parse_int_env(name: str, raw: Optional[str], *, required: bool = False) -> Optional[int]:
    if raw is None or raw.strip() == "":
        if required:
            raise ValueError(f"Missing required environment variable: {name}")
        return None
    try:
        return int(raw.strip())
    except ValueError as exc:
        raise ValueError(f"Environment variable {name} must be an integer, got: {raw!r}") from exc


def _parse_csv_env(raw: Optional[str]) -> tuple[str, ...]:
    if not raw or not raw.strip():
        return ()
    return tuple(item.strip() for item in raw.split(",") if item.strip())


def load_config(env_path: Optional[str | Path] = None) -> Config:
    """Load and validate configuration from environment / .env file."""
    load_dotenv(dotenv_path=env_path, override=False)

    bot_token = (os.getenv("BOT_TOKEN") or "").strip()
    if not bot_token or ":" not in bot_token:
        raise ValueError(
            "BOT_TOKEN is missing or invalid. Copy .env.example to .env and set your BotFather token."
        )

    owner_id = _parse_int_env("OWNER_ID", os.getenv("OWNER_ID"), required=True)
    assert owner_id is not None and owner_id > 0, "OWNER_ID must be a positive Telegram user ID."

    default_log_channel_id = _parse_int_env(
        "DEFAULT_LOG_CHANNEL_ID",
        os.getenv("DEFAULT_LOG_CHANNEL_ID"),
        required=False,
    )
    default_public_log_channel_id = _parse_int_env(
        "DEFAULT_PUBLIC_LOG_CHANNEL_ID",
        os.getenv("DEFAULT_PUBLIC_LOG_CHANNEL_ID"),
        required=False,
    )
    default_public_log_url = (os.getenv("DEFAULT_PUBLIC_LOG_URL") or "").strip()
    force_sub_channel_ids = _parse_csv_env(os.getenv("FORCE_SUB_CHANNEL_ID"))
    force_sub_invite_link = (os.getenv("FORCE_SUB_INVITE_LINK") or "").strip()

    database_path = Path((os.getenv("DATABASE_PATH") or "data/bot.db").strip())
    timezone_name = (os.getenv("TIMEZONE") or "Asia/Kolkata").strip()
    try:
        tz = ZoneInfo(timezone_name)
    except Exception as exc:
        raise ValueError(
            f"Invalid TIMEZONE {timezone_name!r}. Install 'tzdata' or use a valid IANA zone like 'Asia/Kolkata'."
        ) from exc

    log_level = (os.getenv("LOG_LEVEL") or "INFO").strip().upper()
    if log_level not in {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}:
        log_level = "INFO"

    bot_name = (os.getenv("BOT_NAME") or "Digital Store Bot").strip()

    return Config(
        bot_token=bot_token,
        owner_id=owner_id,
        default_log_channel_id=default_log_channel_id,
        default_public_log_channel_id=default_public_log_channel_id,
        default_public_log_url=default_public_log_url,
        force_sub_channel_ids=force_sub_channel_ids,
        force_sub_invite_link=force_sub_invite_link,
        database_path=database_path,
        timezone_name=timezone_name,
        timezone=tz,
        log_level=log_level,
        bot_name=bot_name,
    )