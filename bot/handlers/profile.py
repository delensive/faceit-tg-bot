"""Profile, session, map stats, and ELO chart handlers."""

from __future__ import annotations

import asyncio
import html

from aiogram import F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import Command, CommandObject, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.types import BufferedInputFile, CallbackQuery, Message

from bot.analytics import (
    compute_session_summary,
    extract_cs2_profile_numbers,
    format_profile_message,
    format_timestamp,
    normalize_map_name,
    parse_map_stats,
    summarize_recent_matches,
    to_int,
)
from bot.charts import render_elo_chart, render_maps_chart
from bot.config import Settings
from bot.db import Database
from bot.faceit_client import FaceitApiError, FaceitClient, FaceitNotFoundError
from bot.handlers.states import BotStates
from bot.keyboards import (
    BTN_GRAPH,
    BTN_MAPS,
    BTN_PROFILE,
    BTN_SESSION,
    elo_graph_inline_kb,
    main_menu_kb,
    profile_inline_kb,
)

router = Router(name="profile")


async def _ensure_linked_player(
    message: Message,
    state: FSMContext,
    db: Database,
) -> tuple[str, str, int | None] | None:
    owner = await db.get_owner()
    if not owner.faceit_player_id or not owner.faceit_nickname:
        await state.set_state(BotStates.waiting_faceit_nick)
        await message.answer(
            "👤 Сначала привяжи свой аккаунт FACEIT. Отправь свой <b>точный никнейм</b>:",
            reply_markup=main_menu_kb(),
        )
        return None
    return owner.faceit_player_id, owner.faceit_nickname, owner.elo_goal


async def _send_profile(
    message: Message,
    faceit: FaceitClient,
    *,
    player_id: str | None = None,
    nickname: str | None = None,
    elo_goal: int | None = None,
    peak_elo: int | None = None,
    use_cache: bool = True,
) -> None:
    try:
        if player_id:
            player = await faceit.get_player_by_id(player_id, use_cache=use_cache)
        elif nickname:
            player = await faceit.get_player_by_nickname(nickname, use_cache=use_cache)
        else:
            return
        pid = str(player["player_id"])
        stats_cs2, recent_items = await asyncio.gather(
            faceit.get_player_stats_cs2(pid, use_cache=use_cache),
            faceit.get_player_recent_cs2_stats(pid, limit=20, use_cache=use_cache),
        )
    except FaceitNotFoundError:
        await message.answer("❌ Игрок с таким ником не найден на FACEIT CS2.")
        return
    except FaceitApiError as exc:
        await message.answer(f"⚠️ Ошибка FACEIT API: {html.escape(exc.message)}")
        return

    recent_form = summarize_recent_matches(recent_items)
    text = format_profile_message(
        player,
        stats_cs2,
        recent_form,
        elo_goal=elo_goal,
        peak_elo=peak_elo,
    )
    await message.answer(text, reply_markup=profile_inline_kb(pid))


@router.message(StateFilter("*"), Command("me"))
@router.message(StateFilter("*"), F.text == BTN_PROFILE)
async def cmd_my_profile(
    message: Message,
    state: FSMContext,
    db: Database,
    faceit: FaceitClient,
) -> None:
    await state.clear()
    linked = await _ensure_linked_player(message, state, db)
    if not linked:
        return
    pid, _, elo_goal = linked
    owner = await db.get_owner()
    await _send_profile(
        message,
        faceit,
        player_id=pid,
        elo_goal=elo_goal,
        peak_elo=owner.peak_elo,
    )


@router.message(StateFilter("*"), Command("player"))
async def cmd_player_lookup(
    message: Message,
    command: CommandObject,
    state: FSMContext,
    faceit: FaceitClient,
) -> None:
    await state.clear()
    nick = (command.args or "").strip()
    if not nick:
        await message.answer("Использование: <code>/player Никнейм</code>")
        return
    await _send_profile(message, faceit, nickname=nick)


@router.message(StateFilter("*"), Command("session"))
@router.message(StateFilter("*"), F.text == BTN_SESSION)
async def cmd_session(
    message: Message,
    state: FSMContext,
    db: Database,
    app_settings: Settings,
) -> None:
    await state.clear()
    linked = await _ensure_linked_player(message, state, db)
    if not linked:
        return
    pid, nick, _ = linked
    owner = await db.get_owner()
    matches = await db.get_recent_matches(pid, limit=40)
    session = compute_session_summary(matches, session_gap_hours=owner.session_gap_hours)

    if not session:
        await message.answer(
            "📭 В базе пока нет сыгранных матчей для расчёта сессии.\n"
            "Сыграй хотя бы одну игру с запущенным ботом (или подожди синхронизации).",
            reply_markup=main_menu_kb(),
        )
        return

    status_label = "🟢 Текущая сессия" if session.is_active else "⚪ Последняя сессия"
    elo_str = (
        f"{'+' if session.net_elo_delta >= 0 else ''}{session.net_elo_delta} ELO"
        if session.net_elo_delta is not None
        else "нет данных о дельте"
    )
    lines = [
        f"🎯 <b>{status_label} — {html.escape(nick)}</b>",
        f"🕒 {format_timestamp(session.started_at, app_settings.tz_offset_hours)} — "
        f"{format_timestamp(session.last_match_at, app_settings.tz_offset_hours)}",
        "",
        f"• Итог: <b>{session.wins}W - {session.losses}L</b> | Баланс: <b>{elo_str}</b>",
        f"• Средние: K/D <b>{session.avg_kd:.2f}</b> | ADR <b>{session.avg_adr:.1f}</b> | HS <b>{session.avg_hs:.0f}%</b>",
    ]
    if owner.tilt_threshold > 0 and session.current_loss_streak >= owner.tilt_threshold:
        lines.append(
            f"🛑 Серия поражений: <b>{session.current_loss_streak}L</b> — аккуратнее с тильтом!"
        )

    lines.append("\n<b>Матчи сессии:</b>")
    for m in session.matches[:12]:
        icon = "✅" if m.result == 1 else "❌"
        delta = ""
        if m.elo_delta is not None:
            delta = f" ({'+' if m.elo_delta >= 0 else ''}{m.elo_delta})"
        lines.append(
            f"{icon} <b>{html.escape(m.map_name)}</b> <code>{html.escape(m.score)}</code> | "
            f"{m.kills}-{m.deaths}-{m.assists} | ADR {m.adr:.0f}{delta}"
        )

    await message.answer("\n".join(lines), reply_markup=main_menu_kb())


@router.message(StateFilter("*"), Command("graph"))
@router.message(StateFilter("*"), F.text == BTN_GRAPH)
async def cmd_graph(
    message: Message,
    state: FSMContext,
    db: Database,
    faceit: FaceitClient,
    app_settings: Settings,
) -> None:
    await state.clear()
    linked = await _ensure_linked_player(message, state, db)
    if not linked:
        return
    pid, nick, elo_goal = linked
    owner = await db.get_owner()

    current_elo = owner.last_known_elo
    try:
        player = await faceit.get_player_by_id(pid, use_cache=True)
        live_elo, _ = extract_cs2_profile_numbers(player)
        if live_elo is not None:
            current_elo = live_elo
    except FaceitApiError:
        pass

    matches = await db.get_recent_matches(pid, limit=60)
    png = render_elo_chart(
        matches,
        nick,
        current_elo=current_elo,
        elo_goal=elo_goal,
        tz_offset_hours=app_settings.tz_offset_hours,
    )
    photo = BufferedInputFile(png, filename="faceit_elo.png")
    elo_points = sum(1 for m in matches if m.elo_after is not None)
    caption = f"📈 Прогресс ELO для <b>{html.escape(nick)}</b>"
    if elo_points < 2:
        caption += (
            "\n<i>График наполняется автоматически после новых матчей. "
            "Форму за последние 20 игр или макс. ELO можно открыть кнопками ниже 👇</i>"
        )
    await message.answer_photo(photo, caption=caption, reply_markup=elo_graph_inline_kb())


@router.message(StateFilter("*"), Command("maps"))
@router.message(StateFilter("*"), F.text == BTN_MAPS)
async def cmd_maps(
    message: Message,
    state: FSMContext,
    db: Database,
    faceit: FaceitClient,
) -> None:
    await state.clear()
    linked = await _ensure_linked_player(message, state, db)
    if not linked:
        return
    pid, nick, _ = linked

    try:
        stats_cs2 = await faceit.get_player_stats_cs2(pid, use_cache=True)
    except FaceitApiError as exc:
        await message.answer(f"⚠️ Ошибка FACEIT API: {html.escape(exc.message)}")
        return

    map_stats = parse_map_stats(stats_cs2)
    if not map_stats:
        await message.answer("🗺 Статистика по картам CS2 пока пустая.")
        return

    png = render_maps_chart(map_stats, nick)
    photo = BufferedInputFile(png, filename="faceit_maps.png")

    sample_maps = [m for m in map_stats if m.matches >= 5] or map_stats
    by_wr = sorted(sample_maps, key=lambda m: (m.win_rate, m.kd_ratio), reverse=True)
    best = ", ".join(f"{m.map_name} ({m.win_rate:.0f}%)" for m in by_wr[:2])
    worst = ", ".join(f"{m.map_name} ({m.win_rate:.0f}%)" for m in reversed(by_wr[-2:]))

    caption = (
        f"🗺 <b>Карты CS2 — {html.escape(nick)}</b>\n"
        f"🔥 Сильные: <b>{html.escape(best)}</b>\n"
        f"⚠️ Слабые: <b>{html.escape(worst)}</b>"
    )
    await message.answer_photo(photo, caption=caption)


@router.callback_query(F.data.startswith("pmaps:"))
async def cb_player_maps(callback: CallbackQuery, faceit: FaceitClient) -> None:
    pid = callback.data.split(":", 1)[1] if callback.data else ""
    if not pid or not callback.message:
        await callback.answer()
        return
    await callback.answer("Загружаю карты...")

    try:
        player, stats_cs2 = await asyncio.gather(
            faceit.get_player_by_id(pid),
            faceit.get_player_stats_cs2(pid),
        )
    except FaceitApiError as exc:
        await callback.message.answer(f"⚠️ Ошибка FACEIT API: {html.escape(exc.message)}")
        return

    map_stats = parse_map_stats(stats_cs2)
    nick = html.escape(str(player.get("nickname", "Игрок")))
    if not map_stats:
        await callback.message.answer(f"🗺 У <b>{nick}</b> нет статистики по картам CS2.")
        return

    lines = [f"🗺 <b>Статистика по картам — {nick}</b>", ""]
    for m in map_stats:
        lines.append(
            f"• <b>{html.escape(m.map_name)}</b>: {m.win_rate:.0f}% WR "
            f"({m.wins}/{m.matches}) | K/D <b>{m.kd_ratio:.2f}</b> | HS {m.hs_pct:.0f}%"
        )
    await callback.message.answer("\n".join(lines))


@router.callback_query(F.data.startswith("phist:"))
async def cb_player_history(callback: CallbackQuery, faceit: FaceitClient) -> None:
    pid = callback.data.split(":", 1)[1] if callback.data else ""
    if not pid or not callback.message:
        await callback.answer()
        return
    await callback.answer("Загружаю матчи...")

    try:
        player, items = await asyncio.gather(
            faceit.get_player_by_id(pid),
            faceit.get_player_recent_cs2_stats(pid, limit=10),
        )
    except FaceitApiError as exc:
        await callback.message.answer(f"⚠️ Ошибка FACEIT API: {html.escape(exc.message)}")
        return

    nick = html.escape(str(player.get("nickname", "Игрок")))
    if not items:
        await callback.message.answer(f"📜 У <b>{nick}</b> нет недавних матчей CS2.")
        return

    lines = [f"📜 <b>Последние {len(items)} игр — {nick}</b>", ""]
    for item in items:
        st = item.get("stats") or {}
        is_win = str(st.get("Result", "0")) == "1"
        icon = "✅" if is_win else "❌"
        map_name = normalize_map_name(st.get("Map"))
        score = html.escape(str(st.get("Score", "?")))
        k = to_int(st.get("Kills"))
        d = to_int(st.get("Deaths"))
        a = to_int(st.get("Assists"))
        adr = st.get("ADR", "?")
        lines.append(
            f"{icon} <b>{html.escape(map_name)}</b> <code>{score}</code> | "
            f"<code>{k}-{d}-{a}</code> | ADR {html.escape(str(adr))}"
        )

    await callback.message.answer("\n".join(lines))


@router.callback_query(F.data.startswith("pref:"))
async def cb_player_refresh(
    callback: CallbackQuery,
    db: Database,
    faceit: FaceitClient,
) -> None:
    pid = callback.data.split(":", 1)[1] if callback.data else ""
    if not pid or not callback.message:
        await callback.answer()
        return

    owner = await db.get_owner()
    is_owner = owner.faceit_player_id == pid
    elo_goal = owner.elo_goal if is_owner else None
    peak_elo = owner.peak_elo if is_owner else None

    try:
        player, stats_cs2, recent_items = await asyncio.gather(
            faceit.get_player_by_id(pid, use_cache=False),
            faceit.get_player_stats_cs2(pid, use_cache=False),
            faceit.get_player_recent_cs2_stats(pid, limit=20, use_cache=False),
        )
    except FaceitApiError as exc:
        await callback.answer(f"Ошибка: {exc.message[:100]}", show_alert=True)
        return

    recent_form = summarize_recent_matches(recent_items)
    text = format_profile_message(
        player,
        stats_cs2,
        recent_form,
        elo_goal=elo_goal,
        peak_elo=peak_elo,
    )
    try:
        await callback.message.edit_text(text, reply_markup=profile_inline_kb(pid))
    except TelegramBadRequest:
        pass
    await callback.answer("Обновлено!")
