"""Application configuration loaded from environment variables."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv


def _parse_optional_int(value: str | None) -> int | None:
    if value is None or not value.strip():
        return None
    return int(value.strip())


@dataclass(frozen=True, slots=True)
class Settings:
    bot_token: str
    faceit_api_key: str
    owner_tg_id: int | None
    default_faceit_nickname: str | None
    poll_interval_seconds: int
    tz_offset_hours: int
    db_path: Path
    session_gap_hours: int = 4

    @classmethod
    def from_env(cls, env_file: str | Path | None = None) -> Settings:
        project_root = Path(__file__).resolve().parent.parent
        default_env = project_root / ".env"
        target_env = env_file if env_file is not None else (default_env if default_env.exists() else None)
        load_dotenv(dotenv_path=target_env, override=False)

        bot_token = os.getenv("BOT_TOKEN", "").strip()
        if not bot_token or bot_token == "your_telegram_bot_token_here":
            raise ValueError("BOT_TOKEN is missing in .env")

        faceit_api_key = os.getenv("FACEIT_API_KEY", "").strip()
        if not faceit_api_key or faceit_api_key == "your_faceit_api_key_here":
            raise ValueError("FACEIT_API_KEY is missing in .env")

        poll_raw = _parse_optional_int(os.getenv("POLL_INTERVAL_SECONDS"))
        poll_interval = max(20, poll_raw if poll_raw is not None else 60)

        tz_raw = _parse_optional_int(os.getenv("TZ_OFFSET_HOURS"))
        tz_offset = tz_raw if tz_raw is not None else 3

        db_raw = os.getenv("DB_PATH", "data/faceit_bot.db").strip() or "data/faceit_bot.db"
        db_path = Path(db_raw)
        if not db_path.is_absolute():
            db_path = project_root / db_path
        nick_raw = os.getenv("DEFAULT_FACEIT_NICKNAME", "").strip() or None

        return cls(
            bot_token=bot_token,
            faceit_api_key=faceit_api_key,
            owner_tg_id=_parse_optional_int(os.getenv("OWNER_TG_ID")),
            default_faceit_nickname=nick_raw,
            poll_interval_seconds=poll_interval,
            tz_offset_hours=tz_offset,
            db_path=db_path,
        )
