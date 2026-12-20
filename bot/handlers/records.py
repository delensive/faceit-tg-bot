"""Personal all-time records, peak ELO management, CS:GO archive, and recent form chart."""

from __future__ import annotations

import asyncio
import html

from aiogram import F, Router
from aiogram.filters import Command, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.types import BufferedInputFile, CallbackQuery, Message

from bot.analytics import format_records_message
from bot.charts import render_recent_form_chart
from bot.db import Database
from bot.faceit_client import FaceitApiError, FaceitClient
from bot.handlers.states import BotStates
from bot.keyboards import BTN_RECORDS, main_menu_kb, records_inline_kb

router = Router(name="records")


async def _send_records_view(
    target_msg: Message,
    db: Database,
    faceit: FaceitClient,
) -> None:
    owner = await db.get_owner()
    if not owner.faceit_player_id or not owner.faceit_nickname:
        await target_msg.answer(
            "👤 Сначала привяжи свой аккаунт FACEIT в разделе ⚙️ Настройки.",
            reply_markup=main_menu_kb(),
        )
        return

    pid = owner.faceit_player_id
    try:
        player, cs2_stats, csgo_stats, recent_100 = await asyncio.gather(
            faceit.get_player_by_id(pid, use_cache=True),
            faceit.get_player_stats_game(pid, "cs2", use_cache=True),
            faceit.get_player_stats_game(pid, "csgo", use_cache=True),
            faceit.get_player_recent_cs2_stats(pid, limit=100, use_cache=True),
        )
    except FaceitApiError as exc:
        await target_msg.answer(f"⚠️ Ошибка FACEIT API: {html.escape(exc.message)}")
        return

    text = format_records_message(
        player,
        cs2_stats,
        csgo_stats,
        recent_100,
        peak_elo=owner.peak_elo,
    )
    await target_msg.answer(text, reply_markup=records_inline_kb())


@router.message(StateFilter("*"), Command("records", "peak"))
@router.message(StateFilter("*"), F.text == BTN_RECORDS)
async def cmd_records(
    message: Message,
    state: FSMContext,
    db: Database,
    faceit: FaceitClient,
) -> None:
    await state.clear()
    await _send_records_view(message, db, faceit)


@router.callback_query(F.data == "rec:open")
async def cb_open_records(
    callback: CallbackQuery,
    db: Database,
    faceit: FaceitClient,
) -> None:
    await callback.answer()
    if callback.message:
        await _send_records_view(callback.message, db, faceit)


@router.callback_query(F.data == "rec:set_peak")
async def cb_set_peak_prompt(callback: CallbackQuery, state: FSMContext) -> None:
    await state.set_state(BotStates.waiting_peak_elo)
    if callback.message:
        await callback.message.answer(
            "🏔 Введи своё максимальное ELO за всё время (например, <code>2400</code>) "
            "или <code>0</code> для сброса к текущему:"
        )
    await callback.answer()


@router.message(BotStates.waiting_peak_elo, F.text)
async def fsm_save_peak_elo(
    message: Message,
    state: FSMContext,
    db: Database,
) -> None:
    raw = (message.text or "").strip()
    if not raw.isdigit():
        await message.answer("Введи целое число (например, <code>2400</code>) или <code>0</code>:")
        return

    val = int(raw)
    await state.clear()
    owner = await db.get_owner()

    if val == 0:
        await db.set_peak_elo(owner.last_known_elo, None)
        await message.answer(
            "🏔 Макс. ELO сброшено к текущему значению.",
            reply_markup=main_menu_kb(),
        )
        return

    if val < 100 or val > 10000:
        await message.answer("Укажи реалистичное значение ELO (от 100 до 10000).")
        return

    await db.set_peak_elo(val, None)
    await message.answer(
        f"🏔 Макс. ELO за всё время сохранено: <b>{val}</b>!\n"
        "Оно будет отображаться в «📊 Мой профиль» и «🏆 Рекорды», а при новом рекорде обновится само.",
        reply_markup=main_menu_kb(),
    )


@router.callback_query(F.data == "rec:form_chart")
async def cb_recent_form_chart(
    callback: CallbackQuery,
    db: Database,
    faceit: FaceitClient,
) -> None:
    owner = await db.get_owner()
    if not owner.faceit_player_id or not owner.faceit_nickname or not callback.message:
        await callback.answer("Сначала привяжи FACEIT аккаунт.", show_alert=True)
        return

    await callback.answer("Строю график формы...")
    try:
        recent_items = await faceit.get_player_recent_cs2_stats(
            owner.faceit_player_id,
            limit=20,
            use_cache=True,
        )
    except FaceitApiError as exc:
        await callback.message.answer(f"⚠️ Ошибка FACEIT API: {html.escape(exc.message)}")
        return

    png = render_recent_form_chart(recent_items, owner.faceit_nickname)
    photo = BufferedInputFile(png, filename="faceit_form_20.png")
    await callback.message.answer_photo(
        photo,
        caption=f"📊 K/D по последним {len(recent_items)} играм CS2 — <b>{html.escape(owner.faceit_nickname)}</b>",
    )
