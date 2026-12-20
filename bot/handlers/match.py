"""Match lobby analysis and scoreboard handlers."""

from __future__ import annotations

import html

from aiogram import F, Router
from aiogram.filters import Command, CommandObject, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from bot.analytics import extract_match_id, format_lobby_report, format_scoreboard_text
from bot.db import Database
from bot.faceit_client import FaceitApiError, FaceitClient, FaceitNotFoundError
from bot.handlers.states import BotStates
from bot.keyboards import BTN_MATCH, lobby_inline_kb, main_menu_kb
from bot.services import analyze_match_lobby, split_html_message

router = Router(name="match")


async def _send_lobby_analysis(
    message: Message,
    db: Database,
    faceit: FaceitClient,
    match_id: str,
) -> None:
    wait_msg = await message.answer("⏳ Собираю статистику всех 10 игроков, стаки и карты...")
    owner = await db.get_owner()

    try:
        analysis = await analyze_match_lobby(db, faceit, match_id, owner.faceit_player_id)
    except FaceitNotFoundError:
        await wait_msg.edit_text("❌ Матч с таким ID не найден на FACEIT.")
        return
    except FaceitApiError as exc:
        await wait_msg.edit_text(f"⚠️ Ошибка FACEIT API: {html.escape(exc.message)}")
        return

    report = format_lobby_report(analysis)
    chunks = split_html_message(report)
    kb = lobby_inline_kb(analysis.match_id, analysis.faceit_url)

    await wait_msg.edit_text(
        chunks[0],
        reply_markup=kb if len(chunks) == 1 else None,
        disable_web_page_preview=True,
    )
    for idx, extra in enumerate(chunks[1:], start=1):
        is_last = idx == len(chunks) - 1
        await message.answer(
            extra,
            reply_markup=kb if is_last else None,
            disable_web_page_preview=True,
        )


@router.message(StateFilter("*"), Command("match"))
async def cmd_match(
    message: Message,
    command: CommandObject,
    state: FSMContext,
    db: Database,
    faceit: FaceitClient,
) -> None:
    await state.clear()
    raw = (command.args or "").strip()
    if not raw:
        await state.set_state(BotStates.waiting_match_url)
        await message.answer(
            "🔍 Отправь <b>ссылку на комнату матча FACEIT</b> (или ID матча):",
            reply_markup=main_menu_kb(),
        )
        return

    match_id = extract_match_id(raw)
    if not match_id:
        await message.answer("❌ Не смог распознать ID матча в этой строке.")
        return
    await _send_lobby_analysis(message, db, faceit, match_id)


@router.message(StateFilter("*"), F.text == BTN_MATCH)
async def btn_match_prompt(message: Message, state: FSMContext) -> None:
    await state.clear()
    await state.set_state(BotStates.waiting_match_url)
    await message.answer(
        "🔍 Вставь <b>ссылку на комнату матча FACEIT</b> (например, <code>https://www.faceit.com/en/cs2/room/1-...</code>):",
        reply_markup=main_menu_kb(),
    )


@router.message(BotStates.waiting_match_url, F.text)
async def handle_waiting_match_url(
    message: Message,
    state: FSMContext,
    db: Database,
    faceit: FaceitClient,
) -> None:
    match_id = extract_match_id(message.text or "")
    if not match_id:
        await message.answer(
            "❌ Это не похоже на ссылку или ID матча FACEIT.\n"
            "Пришли ссылку вида <code>https://www.faceit.com/en/cs2/room/1-...</code> или нажми /cancel."
        )
        return
    await state.clear()
    await _send_lobby_analysis(message, db, faceit, match_id)


@router.message(StateFilter(None), F.text.func(lambda t: extract_match_id(t or "") is not None))
async def auto_detect_match_url(
    message: Message,
    db: Database,
    faceit: FaceitClient,
) -> None:
    match_id = extract_match_id(message.text or "")
    if match_id:
        await _send_lobby_analysis(message, db, faceit, match_id)


@router.callback_query(F.data.startswith("rl:"))
async def cb_refresh_lobby(
    callback: CallbackQuery,
    db: Database,
    faceit: FaceitClient,
) -> None:
    match_id = callback.data.split(":", 1)[1] if callback.data else ""
    if not match_id or not callback.message:
        await callback.answer()
        return

    await callback.answer("Обновляю лобби...")
    owner = await db.get_owner()
    try:
        analysis = await analyze_match_lobby(db, faceit, match_id, owner.faceit_player_id)
    except FaceitApiError as exc:
        await callback.message.answer(f"⚠️ Ошибка FACEIT API: {html.escape(exc.message)}")
        return

    report = format_lobby_report(analysis)
    chunks = split_html_message(report)
    kb = lobby_inline_kb(analysis.match_id, analysis.faceit_url)
    for idx, chunk in enumerate(chunks):
        await callback.message.answer(
            chunk,
            reply_markup=kb if idx == len(chunks) - 1 else None,
            disable_web_page_preview=True,
        )


@router.callback_query(F.data.startswith("sb:"))
async def cb_show_scoreboard(
    callback: CallbackQuery,
    db: Database,
    faceit: FaceitClient,
) -> None:
    match_id = callback.data.split(":", 1)[1] if callback.data else ""
    if not match_id or not callback.message:
        await callback.answer()
        return

    await callback.answer("Загружаю скорборд...")
    scoreboard = await db.get_match_scoreboard(match_id)
    if not scoreboard:
        try:
            scoreboard = await faceit.get_match_stats(match_id)
        except FaceitApiError as exc:
            await callback.message.answer(f"⚠️ Ошибка FACEIT API: {html.escape(exc.message)}")
            return

    if not scoreboard:
        await callback.message.answer("📋 Скорборд для этого матча недоступен.")
        return

    text = format_scoreboard_text(match_id, scoreboard)
    for chunk in split_html_message(text):
        await callback.message.answer(chunk)
