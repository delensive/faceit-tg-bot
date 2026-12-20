"""Personal settings and FACEIT account binding handlers."""

from __future__ import annotations

import html

from aiogram import F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import Command, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from bot.analytics import extract_cs2_profile_numbers
from bot.config import Settings
from bot.db import Database, OwnerProfile
from bot.faceit_client import FaceitApiError, FaceitClient, FaceitNotFoundError
from bot.handlers.states import BotStates
from bot.keyboards import BTN_SETTINGS, main_menu_kb, settings_kb
from bot.monitor import MatchMonitor
from bot.services import seed_recent_matches

router = Router(name="settings")

TILT_CYCLE = [0, 2, 3, 4, 5]


def _render_settings_text(owner: OwnerProfile, app_settings: Settings) -> str:
    nick = html.escape(owner.faceit_nickname) if owner.faceit_nickname else "не привязан"
    elo = owner.last_known_elo if owner.last_known_elo is not None else "?"
    goal = f"{owner.elo_goal} ELO" if owner.elo_goal else "не задана"
    notify = "включены" if owner.notify_matches else "отключены"
    tilt = f"после {owner.tilt_threshold} поражений подряд" if owner.tilt_threshold > 0 else "выключен"

    return (
        "⚙️ <b>Настройки бота</b>\n\n"
        f"• Аккаунт FACEIT: <b>{nick}</b> (ELO: <b>{elo}</b>)\n"
        f"• Цель по ELO: <b>{goal}</b>\n"
        f"• Уведомления после игр: <b>{notify}</b>\n"
        f"• Анти-тильт предупреждение: <b>{tilt}</b>\n"
        f"• Интервал проверки: каждые <b>{app_settings.poll_interval_seconds} сек</b>"
    )


@router.message(StateFilter("*"), Command("settings"))
@router.message(StateFilter("*"), F.text == BTN_SETTINGS)
async def cmd_settings(
    message: Message,
    state: FSMContext,
    db: Database,
    app_settings: Settings,
) -> None:
    await state.clear()
    owner = await db.get_owner()
    await message.answer(
        _render_settings_text(owner, app_settings),
        reply_markup=settings_kb(owner),
    )


@router.callback_query(F.data == "set:nick")
async def cb_change_nick(callback: CallbackQuery, state: FSMContext) -> None:
    await state.set_state(BotStates.waiting_faceit_nick)
    if callback.message:
        await callback.message.answer(
            "👤 Напиши свой <b>точный никнейм на FACEIT</b> (или /cancel):"
        )
    await callback.answer()


@router.message(BotStates.waiting_faceit_nick, F.text)
async def fsm_bind_faceit_nick(
    message: Message,
    state: FSMContext,
    db: Database,
    faceit: FaceitClient,
) -> None:
    nickname = (message.text or "").strip()
    if not nickname:
        await message.answer("Напиши непустой никнейм или /cancel.")
        return

    wait_msg = await message.answer("⏳ Проверяю профиль на FACEIT и подгружаю историю матчей...")
    try:
        player = await faceit.get_player_by_nickname(nickname, use_cache=False)
    except FaceitNotFoundError:
        await wait_msg.edit_text(
            f"❌ Игрок <b>{html.escape(nickname)}</b> не найден на FACEIT.\n"
            "Проверь точное написание ника (включая регистр) и попробуй ещё раз:"
        )
        return
    except FaceitApiError as exc:
        await wait_msg.edit_text(f"⚠️ Ошибка FACEIT API: {html.escape(exc.message)}")
        return

    pid = str(player["player_id"])
    canonical_nick = str(player.get("nickname", nickname))
    elo, lvl = extract_cs2_profile_numbers(player)

    newest_match_id = await seed_recent_matches(db, faceit, pid, elo, limit=12)
    await db.set_faceit_account(pid, canonical_nick, elo, newest_match_id)
    await state.clear()

    await wait_msg.edit_text(
        f"✅ Аккаунт <b>{html.escape(canonical_nick)}</b> успешно привязан!\n"
        f"⭐ Уровень: <b>{lvl if lvl is not None else '?'}</b> | ELO: <b>{elo if elo is not None else '?'}</b>\n\n"
        "Я уже сохранил твои недавние игры в базу и буду автоматически присылать разбор после каждого нового матча."
    )
    await message.answer("Готово! Пользуйся меню 👇", reply_markup=main_menu_kb())


@router.callback_query(F.data == "set:notify")
async def cb_toggle_notify(
    callback: CallbackQuery,
    db: Database,
    app_settings: Settings,
) -> None:
    owner = await db.get_owner()
    await db.set_notify_matches(not owner.notify_matches)
    updated = await db.get_owner()
    if callback.message:
        try:
            await callback.message.edit_text(
                _render_settings_text(updated, app_settings),
                reply_markup=settings_kb(updated),
            )
        except TelegramBadRequest:
            pass
    await callback.answer("Настройка обновлена")


@router.callback_query(F.data == "set:tilt")
async def cb_cycle_tilt(
    callback: CallbackQuery,
    db: Database,
    app_settings: Settings,
) -> None:
    owner = await db.get_owner()
    if owner.tilt_threshold in TILT_CYCLE:
        nxt = TILT_CYCLE[(TILT_CYCLE.index(owner.tilt_threshold) + 1) % len(TILT_CYCLE)]
    else:
        nxt = 3
    await db.set_tilt_threshold(nxt)
    updated = await db.get_owner()
    if callback.message:
        try:
            await callback.message.edit_text(
                _render_settings_text(updated, app_settings),
                reply_markup=settings_kb(updated),
            )
        except TelegramBadRequest:
            pass
    await callback.answer(
        f"Анти-тильт: {nxt} луза" if nxt > 0 else "Анти-тильт выключен"
    )


@router.callback_query(F.data == "set:goal")
async def cb_set_goal(callback: CallbackQuery, state: FSMContext) -> None:
    await state.set_state(BotStates.waiting_elo_goal)
    if callback.message:
        await callback.message.answer(
            "🎯 Введи желаемую цель по ELO (например, <code>2001</code>) или <code>0</code> чтобы сбросить:"
        )
    await callback.answer()


@router.message(BotStates.waiting_elo_goal, F.text)
async def fsm_save_elo_goal(
    message: Message,
    state: FSMContext,
    db: Database,
) -> None:
    raw = (message.text or "").strip()
    if not raw.isdigit():
        await message.answer("Введи целое число (например, <code>2001</code>) или <code>0</code>:")
        return
    val = int(raw)
    await state.clear()
    if val == 0:
        await db.set_elo_goal(None)
        await message.answer("🎯 Цель по ELO сброшена.", reply_markup=main_menu_kb())
        return
    if val < 100 or val > 10000:
        await message.answer("Укажи реалистичное значение ELO (от 100 до 10000).")
        return
    await db.set_elo_goal(val)
    await message.answer(f"🎯 Новая цель: <b>{val} ELO</b>!", reply_markup=main_menu_kb())


@router.callback_query(F.data == "set:check")
async def cb_force_check(
    callback: CallbackQuery,
    db: Database,
    monitor: MatchMonitor,
) -> None:
    owner = await db.get_owner()
    if not owner.faceit_player_id:
        await callback.answer("Сначала привяжи FACEIT ник!", show_alert=True)
        return

    await callback.answer("Проверяю FACEIT...")
    try:
        saved = await monitor.check_once()
    except FaceitApiError as exc:
        if callback.message:
            await callback.message.answer(f"⚠️ Ошибка FACEIT API: {html.escape(exc.message)}")
        return

    if callback.message:
        if saved:
            await callback.message.answer(
                f"✅ Синхронизировано новых матчей: <b>{len(saved)}</b>."
            )
        else:
            await callback.message.answer("✅ Новых завершённых матчей пока нет, всё актуально.")
