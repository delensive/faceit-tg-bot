"""Application entrypoint for the personal FACEIT CS2 Telegram bot."""

from __future__ import annotations

import asyncio
import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.exceptions import TelegramConflictError, TelegramNetworkError, TelegramUnauthorizedError
from aiogram.fsm.storage.memory import MemoryStorage

from bot.analytics import extract_cs2_profile_numbers
from bot.config import Settings
from bot.db import Database
from bot.faceit_client import FaceitApiError, FaceitClient
from bot.handlers import register_handlers
from bot.monitor import MatchMonitor
from bot.services import seed_recent_matches

logger = logging.getLogger(__name__)


async def _bootstrap_default_faceit_account(
    settings: Settings,
    db: Database,
    faceit: FaceitClient,
) -> None:
    if not settings.default_faceit_nickname:
        return
    owner = await db.get_owner()
    if owner.faceit_player_id:
        return
    try:
        player = await faceit.get_player_by_nickname(
            settings.default_faceit_nickname,
            use_cache=False,
        )
        pid = str(player["player_id"])
        canonical = str(player.get("nickname", settings.default_faceit_nickname))
        elo, _ = extract_cs2_profile_numbers(player)
        newest_id = await seed_recent_matches(db, faceit, pid, elo, limit=12)
        await db.set_faceit_account(pid, canonical, elo, newest_id)
        logger.info("Auto-linked DEFAULT_FACEIT_NICKNAME=%s (ELO=%s)", canonical, elo)
    except FaceitApiError as exc:
        logger.warning(
            "Could not auto-link DEFAULT_FACEIT_NICKNAME=%s: %s",
            settings.default_faceit_nickname,
            exc,
        )


def _configure_logging(log_dir: Path) -> None:
    log_dir.mkdir(parents=True, exist_ok=True)
    log_format = "%(asctime)s | %(levelname)-8s | %(name)s | %(message)s"
    handlers: list[logging.Handler] = [
        logging.StreamHandler(),
        RotatingFileHandler(
            log_dir / "bot.log",
            maxBytes=2 * 1024 * 1024,
            backupCount=2,
            encoding="utf-8",
        ),
    ]
    logging.basicConfig(
        level=logging.INFO,
        format=log_format,
        handlers=handlers,
        force=True,
    )


async def run_bot() -> None:
    settings = Settings.from_env()
    _configure_logging(settings.db_path.parent)
    db = Database(settings.db_path)
    await db.connect()

    faceit = FaceitClient(settings.faceit_api_key)
    bot = Bot(
        token=settings.bot_token,
        default=DefaultBotProperties(parse_mode=ParseMode.HTML),
    )
    dp = Dispatcher(storage=MemoryStorage())

    monitor = MatchMonitor(
        bot,
        db,
        faceit,
        poll_interval_seconds=settings.poll_interval_seconds,
        tz_offset_hours=settings.tz_offset_hours,
    )

    if settings.owner_tg_id is not None:
        owner = await db.get_owner()
        if owner.telegram_id != settings.owner_tg_id:
            await db.set_telegram_owner(settings.owner_tg_id)

    await _bootstrap_default_faceit_account(settings, db, faceit)

    dp["db"] = db
    dp["faceit"] = faceit
    dp["app_settings"] = settings
    dp["monitor"] = monitor

    register_handlers(dp, settings, db)

    monitor_task = asyncio.create_task(monitor.run(), name="faceit_match_monitor")
    try:
        while True:
            try:
                await bot.delete_webhook(drop_pending_updates=True)
                await dp.start_polling(bot)
                break
            except (TelegramUnauthorizedError, TelegramConflictError):
                raise
            except (TelegramNetworkError, OSError, TimeoutError) as exc:
                logger.warning("Network unavailable (%s). Retrying in 10s...", exc)
                await asyncio.sleep(10)
    finally:
        monitor.stop()
        monitor_task.cancel()
        try:
            await monitor_task
        except asyncio.CancelledError:
            pass
        await bot.session.close()
        await faceit.close()
        await db.close()


def main() -> None:
    try:
        asyncio.run(run_bot())
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
