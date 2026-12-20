"""Background match polling loop with exact +/- ELO calculation and anti-tilt alerts."""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from aiogram import Bot

from bot.analytics import (
    compute_session_summary,
    extract_cs2_profile_numbers,
    format_post_match_message,
)
from bot.db import Database, StoredMatch
from bot.faceit_client import FaceitAuthError, FaceitClient
from bot.keyboards import post_match_kb
from bot.services import fetch_and_store_single_match

logger = logging.getLogger(__name__)


class MatchMonitor:
    """Polls FACEIT for newly finished matches of the bot owner."""

    def __init__(
        self,
        bot: Bot,
        db: Database,
        faceit: FaceitClient,
        *,
        poll_interval_seconds: int = 60,
        tz_offset_hours: int = 3,
    ) -> None:
        self.bot = bot
        self.db = db
        self.faceit = faceit
        self.poll_interval = poll_interval_seconds
        self.tz_offset_hours = tz_offset_hours
        self._stop_event = asyncio.Event()
        self._check_lock = asyncio.Lock()

    def stop(self) -> None:
        self._stop_event.set()

    async def run(self) -> None:
        logger.info("MatchMonitor started (interval=%ss)", self.poll_interval)
        while not self._stop_event.is_set():
            try:
                await self.check_once()
            except FaceitAuthError as exc:
                logger.error("FACEIT API auth failed in monitor: %s", exc)
            except Exception:
                logger.exception("Unexpected error in MatchMonitor tick")

            try:
                await asyncio.wait_for(self._stop_event.wait(), timeout=self.poll_interval)
            except asyncio.TimeoutError:
                continue

    async def check_once(self) -> list[StoredMatch]:
        """Check for newly finished matches once; returns saved matches."""
        async with self._check_lock:
            owner = await self.db.get_owner()
            if not owner.faceit_player_id or not owner.telegram_id:
                return []

            history = await self.faceit.get_player_history(
                owner.faceit_player_id,
                limit=6,
                use_cache=False,
            )
            finished = [
                item for item in history
                if str(item.get("status", "FINISHED")).upper() == "FINISHED"
            ]
            if not finished:
                return []

            new_items: list[dict[str, Any]] = []
            for item in finished:
                mid = str(item.get("match_id", ""))
                if not mid:
                    continue
                if mid == owner.last_seen_match_id or await self.db.has_match(mid):
                    break
                new_items.append(item)

            if not new_items:
                return []

            # Fetch live profile to get updated ELO after the new match(es)
            player_payload = await self.faceit.get_player_by_id(
                owner.faceit_player_id,
                use_cache=False,
            )
            current_elo, _ = extract_cs2_profile_numbers(player_payload)

            # Process oldest-to-newest so DB chronological order stays consistent
            ordered_items = list(reversed(new_items))
            saved: list[StoredMatch] = []

            for idx, item in enumerate(ordered_items):
                is_latest = idx == len(ordered_items) - 1
                if len(ordered_items) == 1 and current_elo is not None and owner.last_known_elo is not None:
                    elo_before = owner.last_known_elo
                    elo_after = current_elo
                    elo_delta = current_elo - owner.last_known_elo
                elif is_latest:
                    elo_before = None
                    elo_after = current_elo
                    elo_delta = None
                else:
                    elo_before = None
                    elo_after = None
                    elo_delta = None

                stored = await fetch_and_store_single_match(
                    self.db,
                    self.faceit,
                    owner.faceit_player_id,
                    item,
                    elo_before=elo_before,
                    elo_after=elo_after,
                    elo_delta=elo_delta,
                )
                if stored:
                    saved.append(stored)

            newest_id = str(finished[0].get("match_id", "")) or owner.last_seen_match_id
            new_peak_reached = await self.db.update_monitor_state(current_elo, newest_id)

            if saved and owner.notify_matches:
                await self._send_notifications(
                    owner,
                    saved,
                    current_elo,
                    new_peak_reached=new_peak_reached,
                )

            return saved

    async def _send_notifications(
        self,
        owner: Any,
        saved_matches: list[StoredMatch],
        current_elo: int | None,
        *,
        new_peak_reached: bool = False,
    ) -> None:
        recent_for_session = await self.db.get_recent_matches(owner.faceit_player_id, limit=25)
        session = compute_session_summary(
            recent_for_session,
            session_gap_hours=owner.session_gap_hours,
        )

        for idx, match in enumerate(saved_matches):
            text = format_post_match_message(
                match,
                tz_offset_hours=self.tz_offset_hours,
                is_new_alert=True,
            )

            # Append brief peak / goal / anti-tilt status on the latest match
            if idx == len(saved_matches) - 1:
                if new_peak_reached and current_elo is not None:
                    text += f"\n\n🏔 <b>Новый личный рекорд ELO: {current_elo}!</b>"

                if owner.elo_goal and current_elo is not None:
                    diff = owner.elo_goal - current_elo
                    if diff <= 0:
                        text += f"\n\n🏆 Цель <b>{owner.elo_goal} ELO</b> достигнута!"
                    else:
                        text += f"\n🎯 До цели ({owner.elo_goal} ELO): <b>{diff}</b>"

                if (
                    session
                    and owner.tilt_threshold > 0
                    and match.result == 0
                    and session.current_loss_streak >= owner.tilt_threshold
                ):
                    text += (
                        f"\n\n🛑 <b>Анти-тильт:</b> уже <b>{session.current_loss_streak} поражения подряд</b> "
                        "в этой сессии. Возможно, стоит сделать перерыв на 15–20 минут!"
                    )

            await self.bot.send_message(
                chat_id=owner.telegram_id,
                text=text,
                reply_markup=post_match_kb(match.match_id),
            )
