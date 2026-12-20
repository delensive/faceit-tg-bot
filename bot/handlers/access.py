"""Owner-only access middleware for private personal bot operation."""

from __future__ import annotations

from typing import Any, Awaitable, Callable

from aiogram import BaseMiddleware
from aiogram.types import CallbackQuery, Message, TelegramObject

from bot.config import Settings
from bot.db import Database


class OwnerGuardMiddleware(BaseMiddleware):
    """Restrict all bot interactions strictly to the single owner in private chat."""

    def __init__(self, settings: Settings, db: Database) -> None:
        self.settings = settings
        self.db = db

    async def __call__(
        self,
        handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: dict[str, Any],
    ) -> Any:
        user = getattr(event, "from_user", None)
        if user is None:
            return None

        chat = event.chat if isinstance(event, Message) else (
            event.message.chat if isinstance(event, CallbackQuery) and event.message else None
        )
        if chat is not None and chat.type != "private":
            if isinstance(event, Message):
                await event.answer("⛔ Это индивидуальный бот. Он работает только в личных сообщениях.")
            elif isinstance(event, CallbackQuery):
                await event.answer("Только в личных сообщениях.", show_alert=True)
            return None

        owner = await self.db.get_owner()
        allowed_id = self.settings.owner_tg_id or owner.telegram_id

        if allowed_id is None:
            await self.db.set_telegram_owner(user.id)
            data["just_bound_owner"] = True
            return await handler(event, data)

        if self.settings.owner_tg_id is not None and owner.telegram_id != self.settings.owner_tg_id:
            await self.db.set_telegram_owner(self.settings.owner_tg_id)

        if user.id != allowed_id:
            if isinstance(event, Message):
                await event.answer("⛔ Это личный FACEIT-бот. Доступ открыт только владельцу.")
            elif isinstance(event, CallbackQuery):
                await event.answer("⛔ Доступ закрыт.", show_alert=True)
            return None

        return await handler(event, data)
