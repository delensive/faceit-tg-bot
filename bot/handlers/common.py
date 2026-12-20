"""Start, help, and cancel commands."""

from __future__ import annotations

import html

from aiogram import F, Router
from aiogram.filters import Command, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from bot.db import Database
from bot.handlers.states import BotStates
from bot.keyboards import main_menu_kb

router = Router(name="common")


@router.message(StateFilter("*"), Command("start"))
async def cmd_start(
    message: Message,
    state: FSMContext,
    db: Database,
    just_bound_owner: bool = False,
) -> None:
    await state.clear()
    owner = await db.get_owner()

    lines = ["👋 <b>Привет! Это твой личный FACEIT CS2-ассистент.</b>"]
    if just_bound_owner and message.from_user:
        lines.append(
            f"🔐 Бот автоматически привязан к твоему Telegram ID: <code>{message.from_user.id}</code>\n"
            "<i>(Можешь также вписать его в OWNER_TG_ID в файле .env)</i>"
        )

    if owner.faceit_nickname:
        lines.append(
            f"\n✅ Активный аккаунт: <b>{html.escape(owner.faceit_nickname)}</b>\n"
            "Выбери действие в меню ниже или просто отправь ссылку на комнату матча FACEIT."
        )
        await message.answer("\n".join(lines), reply_markup=main_menu_kb())
    else:
        lines.append(
            "\nДля начала напиши свой <b>точный никнейм на FACEIT</b> (с учётом регистра), "
            "чтобы привязать профиль и включить трекер матчей:"
        )
        await state.set_state(BotStates.waiting_faceit_nick)
        await message.answer("\n".join(lines), reply_markup=main_menu_kb())


@router.message(StateFilter("*"), Command("help"))
async def cmd_help(message: Message, state: FSMContext) -> None:
    await state.clear()
    text = (
        "📖 <b>Справка по командам</b>\n\n"
        "• <code>/me</code> — твой профиль, форма за 20 игр и ELO\n"
        "• <code>/player Ник</code> — статистика любого игрока FACEIT\n"
        "• <code>/match ссылка</code> — разбор лобби, стаков, карт и заметок\n"
        "  <i>(или просто вставь ссылку на комнату FACEIT в чат!)</i>\n"
        "• <code>/session</code> — статистика текущей игровой сессии\n"
        "• <code>/graph</code> — график изменения ELO и форма за 20 игр\n"
        "• <code>/maps</code> — твой винрейт и K/D по картам\n"
        "• <code>/records</code> — личные рекорды, пик ELO и архив CS:GO\n"
        "• <code>/note Ник текст</code> — быстро сохранить заметку об игроке\n"
        "• <code>/notes</code> — список твоих заметок\n"
        "• <code>/settings</code> — настройки, цель ELO и анти-тильт\n"
        "• <code>/cancel</code> — отменить текущий ввод"
    )
    await message.answer(text, reply_markup=main_menu_kb())


@router.message(StateFilter("*"), Command("cancel"))
async def cmd_cancel(message: Message, state: FSMContext) -> None:
    await state.clear()
    await message.answer("✖️ Действие отменено.", reply_markup=main_menu_kb())


@router.callback_query(StateFilter("*"), F.data == "cancel_fsm")
async def cb_cancel_fsm(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    if callback.message:
        await callback.message.edit_reply_markup(reply_markup=None)
    await callback.answer("Отменено")
