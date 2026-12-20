"""Handler router aggregation and middleware registration."""

from __future__ import annotations

from aiogram import Dispatcher

from bot.config import Settings
from bot.db import Database
from bot.handlers import common, match, notes, profile, records, settings
from bot.handlers.access import OwnerGuardMiddleware


def register_handlers(dp: Dispatcher, app_settings: Settings, db: Database) -> None:
    guard = OwnerGuardMiddleware(app_settings, db)
    dp.message.outer_middleware(guard)
    dp.callback_query.outer_middleware(guard)

    # Order matters: common/menu commands first, match auto-URL detector after explicit commands
    dp.include_router(common.router)
    dp.include_router(settings.router)
    dp.include_router(profile.router)
    dp.include_router(records.router)
    dp.include_router(notes.router)
    dp.include_router(match.router)
