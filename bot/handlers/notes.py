"""Personal player notes handlers (manual and post-match quick picker)."""

from __future__ import annotations

import html

from aiogram import F, Router
from aiogram.filters import Command, CommandObject, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from bot.analytics import format_timestamp, tag_badge
from bot.config import Settings
from bot.db import Database
from bot.faceit_client import FaceitApiError, FaceitClient
from bot.handlers.states import BotStates
from bot.keyboards import (
    BTN_NOTES,
    main_menu_kb,
    note_tags_kb,
    note_targets_kb,
    notes_menu_kb,
)
from bot.services import split_html_message

router = Router(name="notes")


async def _resolve_player_id_safe(faceit: FaceitClient, nickname: str) -> tuple[str | None, str]:
    try:
        player = await faceit.get_player_by_nickname(nickname)
        return str(player["player_id"]), str(player.get("nickname", nickname))
    except FaceitApiError:
        return None, nickname.strip()


@router.message(StateFilter("*"), Command("notes"))
@router.message(StateFilter("*"), F.text == BTN_NOTES)
async def cmd_list_notes(
    message: Message,
    state: FSMContext,
    db: Database,
    app_settings: Settings,
) -> None:
    await state.clear()
    notes = await db.list_notes(limit=40)
    if not notes:
        await message.answer(
            "📝 У тебя пока нет сохранённых заметок об игроках.\n\n"
            "Быстрое добавление: <code>/note Ник комментарий</code>\n"
            "Либо нажми кнопку ниже:",
            reply_markup=notes_menu_kb(),
        )
        return

    lines = [f"📝 <b>Твои заметки об игроках ({len(notes)}):</b>", ""]
    for n in notes:
        dt = format_timestamp(n.updated_at, app_settings.tz_offset_hours)
        lines.append(
            f"• {tag_badge(n.tag)} <b>{html.escape(n.target_nickname)}</b> "
            f"(<i>{dt}</i>): {html.escape(n.note_text)}"
        )

    chunks = split_html_message("\n".join(lines))
    for idx, chunk in enumerate(chunks):
        await message.answer(
            chunk,
            reply_markup=notes_menu_kb() if idx == len(chunks) - 1 else None,
        )


@router.message(StateFilter("*"), Command("note"))
async def cmd_quick_note(
    message: Message,
    command: CommandObject,
    state: FSMContext,
    db: Database,
    faceit: FaceitClient,
) -> None:
    await state.clear()
    raw = (command.args or "").strip()
    parts = raw.split(maxsplit=1)
    if len(parts) < 2:
        await message.answer(
            "Использование: <code>/note Ник текст заметки</code>\n"
            "Например: <code>/note s1mple хорошо коллит на Mirage</code>"
        )
        return

    nick_input, text = parts[0], parts[1].strip()
    pid, resolved_nick = await _resolve_player_id_safe(faceit, nick_input)
    saved = await db.upsert_note(resolved_nick, text, tag="note", player_id=pid)
    await message.answer(
        f"✅ Заметка сохранена: {tag_badge(saved.tag)} <b>{html.escape(saved.target_nickname)}</b> — "
        f"<i>{html.escape(saved.note_text)}</i>",
        reply_markup=main_menu_kb(),
    )


@router.callback_query(F.data == "note_add")
async def cb_note_add(callback: CallbackQuery, state: FSMContext) -> None:
    await state.set_state(BotStates.waiting_note_target_nick)
    if callback.message:
        await callback.message.answer(
            "👤 Напиши <b>никнейм игрока</b> на FACEIT, о котором хочешь оставить заметку:"
        )
    await callback.answer()


@router.callback_query(F.data == "note_del")
async def cb_note_del(callback: CallbackQuery, state: FSMContext) -> None:
    await state.set_state(BotStates.waiting_note_delete)
    if callback.message:
        await callback.message.answer("🗑 Напиши <b>никнейм игрока</b>, чью заметку нужно удалить:")
    await callback.answer()


@router.message(BotStates.waiting_note_target_nick, F.text)
async def fsm_note_target_nick(
    message: Message,
    state: FSMContext,
    faceit: FaceitClient,
) -> None:
    nick_input = (message.text or "").strip()
    if not nick_input:
        await message.answer("Напиши непустой никнейм или /cancel.")
        return

    pid, resolved_nick = await _resolve_player_id_safe(faceit, nick_input)
    await state.update_data(target_player_id=pid, target_nickname=resolved_nick)
    await state.set_state(BotStates.waiting_note_tag)
    await message.answer(
        f"Выбери тег для игрока <b>{html.escape(resolved_nick)}</b>:",
        reply_markup=note_tags_kb(),
    )


@router.callback_query(F.data.startswith("nl:"))
async def cb_post_match_note_list(callback: CallbackQuery, db: Database) -> None:
    match_id = callback.data.split(":", 1)[1] if callback.data else ""
    if not match_id or not callback.message:
        await callback.answer()
        return

    participants = await db.get_match_participants(match_id)
    if not participants:
        await callback.answer("Список участников этого матча не найден.", show_alert=True)
        return

    await callback.message.answer(
        "👤 Выбери игрока из этого матча для заметки:",
        reply_markup=note_targets_kb(match_id, participants),
    )
    await callback.answer()


@router.callback_query(F.data.startswith("np:"))
async def cb_post_match_pick_player(
    callback: CallbackQuery,
    state: FSMContext,
    db: Database,
) -> None:
    parts = (callback.data or "").split(":")
    if len(parts) != 3 or not callback.message:
        await callback.answer()
        return
    match_id = parts[1]
    try:
        idx = int(parts[2])
    except ValueError:
        await callback.answer()
        return

    participants = await db.get_match_participants(match_id)
    if idx < 0 or idx >= len(participants):
        await callback.answer("Игрок не найден.", show_alert=True)
        return

    picked = participants[idx]
    await state.update_data(
        target_player_id=picked["player_id"],
        target_nickname=picked["nickname"],
    )
    await state.set_state(BotStates.waiting_note_tag)
    await callback.message.edit_text(
        f"Выбери тег для игрока <b>{html.escape(picked['nickname'])}</b>:",
        reply_markup=note_tags_kb(),
    )
    await callback.answer()


@router.callback_query(BotStates.waiting_note_tag, F.data.startswith("ntag:"))
async def cb_pick_note_tag(callback: CallbackQuery, state: FSMContext) -> None:
    tag = (callback.data or "").split(":", 1)[1]
    await state.update_data(note_tag=tag)
    await state.set_state(BotStates.waiting_note_text)
    data = await state.get_data()
    nick = html.escape(str(data.get("target_nickname", "игрока")))
    if callback.message:
        await callback.message.edit_text(
            f"✍️ Напиши текст заметки для <b>{nick}</b> ({tag_badge(tag)}):"
        )
    await callback.answer()


@router.message(BotStates.waiting_note_text, F.text)
async def fsm_save_note_text(
    message: Message,
    state: FSMContext,
    db: Database,
) -> None:
    note_text = (message.text or "").strip()
    if not note_text:
        await message.answer("Заметка не должна быть пустой. Напиши текст или /cancel.")
        return
    data = await state.get_data()
    nick = str(data.get("target_nickname", "")).strip()
    pid = data.get("target_player_id")
    tag = str(data.get("note_tag", "note"))
    await state.clear()

    saved = await db.upsert_note(nick, note_text, tag=tag, player_id=pid)
    await message.answer(
        f"✅ Сохранено: {tag_badge(saved.tag)} <b>{html.escape(saved.target_nickname)}</b> — "
        f"<i>{html.escape(saved.note_text)}</i>",
        reply_markup=main_menu_kb(),
    )


@router.message(BotStates.waiting_note_delete, F.text)
async def fsm_delete_note(
    message: Message,
    state: FSMContext,
    db: Database,
) -> None:
    nick = (message.text or "").strip()
    await state.clear()
    deleted = await db.delete_note(nick)
    if deleted:
        await message.answer(
            f"🗑 Заметка для <b>{html.escape(nick)}</b> удалена.",
            reply_markup=main_menu_kb(),
        )
    else:
        await message.answer(
            f"❌ Заметка для <b>{html.escape(nick)}</b> не найдена.",
            reply_markup=main_menu_kb(),
        )
