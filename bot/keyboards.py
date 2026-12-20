"""Reply and inline keyboards for the personal FACEIT Telegram bot."""

from __future__ import annotations

from aiogram.types import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    KeyboardButton,
    ReplyKeyboardMarkup,
)

from bot.analytics import TAG_LABELS
from bot.db import OwnerProfile

BTN_PROFILE = "📊 Мой профиль"
BTN_SESSION = "🎯 Моя сессия"
BTN_GRAPH = "📈 График ELO"
BTN_MAPS = "🗺 Мои карты"
BTN_MATCH = "🔍 Разбор матча"
BTN_NOTES = "📝 Мои заметки"
BTN_RECORDS = "🏆 Рекорды"
BTN_SETTINGS = "⚙️ Настройки"


def main_menu_kb() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text=BTN_PROFILE), KeyboardButton(text=BTN_SESSION)],
            [KeyboardButton(text=BTN_GRAPH), KeyboardButton(text=BTN_MAPS)],
            [KeyboardButton(text=BTN_MATCH), KeyboardButton(text=BTN_NOTES)],
            [KeyboardButton(text=BTN_RECORDS), KeyboardButton(text=BTN_SETTINGS)],
        ],
        resize_keyboard=True,
        is_persistent=True,
    )


def profile_inline_kb(player_id: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="🗺 По картам", callback_data=f"pmaps:{player_id}"),
                InlineKeyboardButton(text="📜 Последние 10 игр", callback_data=f"phist:{player_id}"),
            ],
            [
                InlineKeyboardButton(text="🔄 Обновить", callback_data=f"pref:{player_id}"),
            ],
        ]
    )


def post_match_kb(match_id: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="📋 Скорборд", callback_data=f"sb:{match_id}"),
                InlineKeyboardButton(text="📝 Заметка на игрока", callback_data=f"nl:{match_id}"),
            ],
        ]
    )


def lobby_inline_kb(match_id: str, faceit_url: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="🔄 Обновить лобби", callback_data=f"rl:{match_id}"),
                InlineKeyboardButton(text="🌐 Открыть на FACEIT", url=faceit_url),
            ],
        ]
    )


def note_targets_kb(
    match_id: str,
    participants: list[dict[str, str]],
) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = []
    for idx, p in enumerate(participants):
        prefix = "🟢 " if p["team_side"] == "ally" else "🔴 "
        rows.append(
            [
                InlineKeyboardButton(
                    text=f"{prefix}{p['nickname']}",
                    callback_data=f"np:{match_id}:{idx}",
                )
            ]
        )
    rows.append([InlineKeyboardButton(text="✖️ Отмена", callback_data="cancel_fsm")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def note_tags_kb() -> InlineKeyboardMarkup:
    rows = [
        [InlineKeyboardButton(text=label, callback_data=f"ntag:{tag}")]
        for tag, label in TAG_LABELS.items()
    ]
    rows.append([InlineKeyboardButton(text="✖️ Отмена", callback_data="cancel_fsm")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def notes_menu_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="➕ Добавить заметку", callback_data="note_add"),
                InlineKeyboardButton(text="🗑 Удалить заметку", callback_data="note_del"),
            ]
        ]
    )


def records_inline_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="✏️ Задать макс. ELO за всё время", callback_data="rec:set_peak")],
            [InlineKeyboardButton(text="📊 График формы (20 игр)", callback_data="rec:form_chart")],
        ]
    )


def elo_graph_inline_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="📊 График формы (20 игр)", callback_data="rec:form_chart"),
                InlineKeyboardButton(text="🏆 Рекорды", callback_data="rec:open"),
            ]
        ]
    )


def settings_kb(owner: OwnerProfile) -> InlineKeyboardMarkup:
    notify_label = "🔔 Уведомления: ВКЛ" if owner.notify_matches else "🔕 Уведомления: ВЫКЛ"
    tilt_label = (
        f"🛑 Анти-тильт: {owner.tilt_threshold} луза"
        if owner.tilt_threshold > 0
        else "🛑 Анти-тильт: ВЫКЛ"
    )
    goal_label = f"🎯 Цель ELO: {owner.elo_goal}" if owner.elo_goal else "🎯 Задать цель ELO"
    nick_label = (
        f"👤 Аккаунт: {owner.faceit_nickname}"
        if owner.faceit_nickname
        else "👤 Привязать FACEIT ник"
    )

    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text=nick_label, callback_data="set:nick")],
            [InlineKeyboardButton(text=notify_label, callback_data="set:notify")],
            [InlineKeyboardButton(text=goal_label, callback_data="set:goal")],
            [InlineKeyboardButton(text=tilt_label, callback_data="set:tilt")],
            [InlineKeyboardButton(text="🔄 Проверить матчи сейчас", callback_data="set:check")],
        ]
    )
