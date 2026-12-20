"""Integration tests for SQLite persistence, MatchMonitor, and chart rendering."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from bot.charts import render_elo_chart, render_maps_chart, render_recent_form_chart
from bot.analytics import MapStat
from bot.db import Database, StoredMatch
from bot.monitor import MatchMonitor


class FakeBot:
    def __init__(self) -> None:
        self.sent_messages: list[dict[str, Any]] = []

    async def send_message(self, chat_id: int, text: str, reply_markup: Any = None) -> None:
        self.sent_messages.append(
            {"chat_id": chat_id, "text": text, "reply_markup": reply_markup}
        )


class FakeFaceitClient:
    def __init__(self, history: list[dict[str, Any]], elo: int, match_stats: dict[str, Any]) -> None:
        self._history = history
        self._elo = elo
        self._match_stats = match_stats

    async def get_player_history(self, player_id: str, *, limit: int = 6, use_cache: bool = False) -> list[dict[str, Any]]:
        return self._history

    async def get_player_by_id(self, player_id: str, *, use_cache: bool = False) -> dict[str, Any]:
        return {
            "player_id": player_id,
            "nickname": "Hero",
            "games": {"cs2": {"faceit_elo": self._elo, "skill_level": 8}},
        }

    async def get_match_stats(self, match_id: str, *, use_cache: bool = False) -> dict[str, Any]:
        return self._match_stats

    async def get_match(self, match_id: str, *, use_cache: bool = False) -> dict[str, Any]:
        return {"match_id": match_id, "finished_at": 1_700_005_000}


@pytest.mark.asyncio
async def test_database_notes_and_encounters(tmp_path: Path) -> None:
    db = Database(tmp_path / "test.db")
    await db.connect()
    try:
        await db.set_telegram_owner(12345)
        await db.set_faceit_account("owner-1", "Hero", 1600, "m-old")

        # Note saved by nickname gets upgraded cleanly when player_id is later provided
        await db.upsert_note("AllyDude", "норм чел", tag="good")
        await db.upsert_note("AllyDude", "очень круто играет", tag="carry", player_id="p-ally")
        notes = await db.list_notes()
        assert len(notes) == 1
        assert notes[0].target_key == "p-ally"
        assert notes[0].tag == "carry"

        match = StoredMatch(
            match_id="m-1",
            player_id="owner-1",
            map_name="Mirage",
            score="13:10",
            result=1,
            kills=21,
            deaths=15,
            assists=4,
            adr=92.5,
            hs_pct=52.0,
            kr_ratio=0.91,
            mvps=3,
            elo_before=1575,
            elo_after=1600,
            elo_delta=25,
            finished_at=1_700_000_000,
            raw_scoreboard_json="{}",
        )
        await db.save_match(
            match,
            [("p-ally", "AllyDude", "ally"), ("p-enemy", "EnemyDude", "enemy")],
        )

        encounters = await db.get_encounters_for_players("owner-1", ["p-ally", "p-enemy"])
        assert encounters["p-ally"].with_me == 1
        assert encounters["p-ally"].wins_with_me == 1
        assert encounters["p-enemy"].against_me == 1

        assert await db.delete_note("AllyDude") is True
        assert await db.list_notes() == []

        await db.set_peak_elo(2400, None)
        owner = await db.get_owner()
        assert owner.peak_elo == 2400
        assert owner.peak_elo_at is None
        assert await db.update_monitor_state(2420, "m-2") is True
        assert (await db.get_owner()).peak_elo == 2420
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_match_monitor_computes_exact_elo_and_anti_tilt(tmp_path: Path) -> None:
    db = Database(tmp_path / "monitor.db")
    await db.connect()
    try:
        await db.set_telegram_owner(777)
        await db.set_faceit_account("owner-1", "Hero", 1600, "m-prev")
        await db.set_tilt_threshold(2)
        await db.set_elo_goal(1751)

        # Save one prior loss so a second consecutive loss triggers anti-tilt
        await db.save_match(
            StoredMatch(
                "m-prev", "owner-1", "Inferno", "9:13", 0, 14, 18, 2, 70.0, 40.0, 0.64, 1,
                1625, 1600, -25, 1_700_001_000, "{}",
            ),
            [],
        )

        fake_stats = {
            "rounds": [
                {
                    "round_stats": {"Map": "de_mirage", "Score": "11 / 13"},
                    "teams": [
                        {
                            "team_id": "t1",
                            "team_stats": {"Team": "Team 1", "Team Win": "0"},
                            "players": [
                                {
                                    "player_id": "owner-1",
                                    "nickname": "Hero",
                                    "player_stats": {
                                        "Kills": "19",
                                        "Deaths": "17",
                                        "Assists": "6",
                                        "ADR": "88.5",
                                        "Headshots %": "47",
                                        "K/R Ratio": "0.79",
                                        "MVPs": "2",
                                        "Result": "0",
                                    },
                                },
                                {
                                    "player_id": "p-mate",
                                    "nickname": "Teammate",
                                    "player_stats": {"Kills": "12", "Deaths": "18", "Assists": "3"},
                                },
                            ],
                        },
                        {
                            "team_id": "t2",
                            "team_stats": {"Team": "Team 2", "Team Win": "1"},
                            "players": [
                                {
                                    "player_id": "p-opp",
                                    "nickname": "Opponent",
                                    "player_stats": {"Kills": "24", "Deaths": "14", "Assists": "5"},
                                },
                            ],
                        },
                    ],
                }
            ]
        }

        bot = FakeBot()
        faceit = FakeFaceitClient(
            history=[{"match_id": "m-new", "status": "FINISHED", "finished_at": 1_700_003_000}],
            elo=1635,
            match_stats=fake_stats,
        )
        monitor = MatchMonitor(bot, db, faceit, poll_interval_seconds=60)  # type: ignore[arg-type]

        saved = await monitor.check_once()
        assert len(saved) == 1
        assert saved[0].elo_before == 1600
        assert saved[0].elo_after == 1635
        assert saved[0].elo_delta == 35

        assert len(bot.sent_messages) == 1
        msg_text = bot.sent_messages[0]["text"]
        assert "+35" in msg_text
        assert "1635" in msg_text
        assert "Анти-тильт" in msg_text
        assert "Новый личный рекорд ELO: 1635" in msg_text

        participants = await db.get_match_participants("m-new")
        assert len(participants) == 2
    finally:
        await db.close()


def test_chart_renderers_produce_valid_png() -> None:
    matches = [
        StoredMatch("m1", "p1", "Mirage", "13:8", 1, 20, 12, 4, 90.0, 50.0, 0.9, 3, 1500, 1525, 25, 1_700_000_000, None),
        StoredMatch("m2", "p1", "Nuke", "13:10", 1, 22, 14, 3, 95.0, 48.0, 0.95, 4, 1525, 1551, 26, 1_700_004_000, None),
    ]
    elo_png = render_elo_chart(matches, "Hero", current_elo=1551, elo_goal=1751)
    assert elo_png.startswith(b"\x89PNG\r\n\x1a\n")

    empty_elo_png = render_elo_chart([], "Hero", current_elo=1551, elo_goal=None)
    assert empty_elo_png.startswith(b"\x89PNG\r\n\x1a\n")

    form_png = render_recent_form_chart(
        [
            {"stats": {"Map": "de_mirage", "Result": "1", "Kills": "22", "Deaths": "14"}},
            {"stats": {"Map": "de_nuke", "Result": "0", "Kills": "14", "Deaths": "18"}},
        ],
        "Hero",
    )
    assert form_png.startswith(b"\x89PNG\r\n\x1a\n")

    maps_png = render_maps_chart(
        [
            MapStat("Mirage", 30, 18, 60.0, 1.2, 50.0),
            MapStat("Inferno", 20, 8, 40.0, 0.95, 42.0),
        ],
        "Hero",
    )
    assert maps_png.startswith(b"\x89PNG\r\n\x1a\n")
