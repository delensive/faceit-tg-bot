"""Unit tests for FACEIT analytics, map veto logic, stack detection, and formatting."""

from __future__ import annotations

from bot.analytics import (
    LobbyAnalysis,
    LobbyPlayerAnalysis,
    MapStat,
    RecentForm,
    analyze_map_pool,
    compute_session_summary,
    detect_stacks,
    elo_progress_text,
    extract_match_id,
    format_lobby_report,
    format_profile_message,
    format_records_message,
    normalize_map_name,
    parse_map_stats,
    summarize_recent_matches,
)
from bot.db import StoredMatch
from bot.services import split_html_message


def _dummy_player(
    pid: str,
    nick: str,
    elo: int = 1500,
    recent_results: dict[str, str] | None = None,
    map_stats: dict[str, MapStat] | None = None,
) -> LobbyPlayerAnalysis:
    return LobbyPlayerAnalysis(
        player_id=pid,
        nickname=nick,
        elo=elo,
        skill_level=7,
        career_matches=200,
        career_win_rate=52.0,
        career_kd=1.1,
        career_hs=45.0,
        recent=RecentForm(
            matches_count=10,
            wins=6,
            win_rate=60.0,
            kd_ratio=1.2,
            avg_kills=18.0,
            avg_deaths=15.0,
            avg_adr=85.0,
            avg_kr=0.8,
            avg_hs=48.0,
            streak_count=2,
            streak_is_win=True,
            form_icons="✅✅❌✅✅",
            recent_match_results=recent_results or {},
        ),
        map_stats=map_stats or {},
    )


def test_extract_match_id_variants() -> None:
    mid = "1-18aa5180-f8a1-43e6-80aa-0fd79a090e6b"
    assert extract_match_id(f"https://www.faceit.com/en/cs2/room/{mid}") == mid
    assert extract_match_id(f"https://www.faceit.com/ru/cs2/room/{mid}/scoreboard") == mid
    assert extract_match_id(f"faceit.com/en/csgo/room/{mid}") == mid
    assert extract_match_id(mid) == mid
    assert extract_match_id("hello world") is None


def test_normalize_map_name_and_elo_thresholds() -> None:
    assert normalize_map_name("de_mirage") == "Mirage"
    assert normalize_map_name("De_Dust2") == "Dust2"
    assert normalize_map_name("de_anubis") == "Anubis"
    assert normalize_map_name("de_train") == "Train"

    assert "501" in elo_progress_text(500)
    assert "751" in elo_progress_text(501)
    assert "2001" in elo_progress_text(2000)
    assert "Уровень 10" in elo_progress_text(2350)


def test_parse_map_stats_aggregates_5v5() -> None:
    payload = {
        "segments": [
            {
                "type": "Map",
                "mode": "5v5",
                "label": "de_mirage",
                "stats": {
                    "Matches": "20",
                    "Wins": "12",
                    "Average K/D Ratio": "1.20",
                    "Average Headshots %": "50",
                },
            },
            {
                "type": "Map",
                "mode": "2v2",
                "label": "de_mirage",
                "stats": {"Matches": "99", "Wins": "99"},
            },
            {
                "type": "Map",
                "mode": "5v5",
                "label": "de_inferno",
                "stats": {
                    "Matches": "10",
                    "Wins": "4",
                    "Average K/D Ratio": "0.95",
                    "Average Headshots %": "40",
                },
            },
        ]
    }
    parsed = parse_map_stats(payload)
    assert len(parsed) == 2
    assert parsed[0].map_name == "Mirage"
    assert parsed[0].matches == 20
    assert parsed[0].win_rate == 60.0


def test_summarize_recent_matches() -> None:
    items = [
        {"match_id": "m1", "stats": {"Result": "1", "Kills": "24", "Deaths": "12", "ADR": "100", "K/R Ratio": "1.0", "Headshots %": "50"}},
        {"match_id": "m2", "stats": {"Result": "1", "Kills": "16", "Deaths": "13", "ADR": "80", "K/R Rate": "0.8", "Headshots %": "40"}},
        {"match_id": "m3", "stats": {"Result": "0", "Kills": "10", "Deaths": "15", "ADR": "60", "K/R Ratio": "0.6", "Headshots %": "30"}},
    ]
    summary = summarize_recent_matches(items)
    assert summary.matches_count == 3
    assert summary.wins == 2
    assert summary.streak_count == 2
    assert summary.streak_is_win is True
    assert summary.form_icons == "✅✅❌"
    assert round(summary.kd_ratio, 2) == 1.25
    assert round(summary.avg_adr, 1) == 80.0
    assert round(summary.avg_kr, 2) == 0.80


def test_detect_stacks() -> None:
    p1 = _dummy_player("p1", "Alpha", recent_results={"a": "1", "b": "0", "cur": "1"})
    p2 = _dummy_player("p2", "Bravo", recent_results={"a": "1", "b": "0", "cur": "1"})
    p3 = _dummy_player("p3", "Charlie", recent_results={"a": "0", "c": "1"})  # opposite result on 'a'
    p4 = _dummy_player("p4", "Delta", recent_results={"x": "1", "cur": "1"})
    players = [p1, p2, p3, p4]

    detect_stacks(players, current_match_id="cur")
    assert p1.stack_label == "Пати A"
    assert p2.stack_label == "Пати A"
    assert p3.stack_label is None
    assert p4.stack_label is None


def test_analyze_map_pool_prefers_strong_team_map() -> None:
    t1 = [
        _dummy_player(
            f"1_{i}",
            f"T1_{i}",
            map_stats={
                "Mirage": MapStat("Mirage", 40, 28, 70.0, 1.2, 50.0),
                "Nuke": MapStat("Nuke", 30, 9, 30.0, 0.8, 40.0),
            },
        )
        for i in range(5)
    ]
    t2 = [
        _dummy_player(
            f"2_{i}",
            f"T2_{i}",
            map_stats={
                "Mirage": MapStat("Mirage", 30, 12, 40.0, 0.9, 45.0),
                "Nuke": MapStat("Nuke", 40, 28, 70.0, 1.2, 45.0),
            },
        )
        for i in range(5)
    ]
    match_payload = {
        "voting": {
            "map": {
                "entities": [{"name": "de_mirage"}, {"name": "de_nuke"}],
                "pick": [],
            }
        }
    }
    edges, picked = analyze_map_pool(match_payload, t1, t2)
    assert picked == []
    assert edges[0].map_name == "Mirage"
    assert edges[0].edge > 15.0
    assert edges[-1].map_name == "Nuke"
    assert edges[-1].edge < -15.0


def test_compute_session_summary_groups_by_gap() -> None:
    base = 1_700_000_000
    matches = [
        StoredMatch("m3", "p1", "Mirage", "10:13", 0, 15, 20, 4, 70.0, 40.0, 0.65, 1, 1525, 1500, -25, base + 7200, None),
        StoredMatch("m2", "p1", "Inferno", "11:13", 0, 18, 19, 3, 80.0, 45.0, 0.75, 2, 1550, 1525, -25, base + 3600, None),
        StoredMatch("m1", "p1", "Nuke", "13:7", 1, 22, 11, 5, 95.0, 50.0, 1.0, 4, 1525, 1550, +25, base, None),
        # Old match from previous day (> 4h gap)
        StoredMatch("m0", "p1", "Ancient", "13:5", 1, 20, 10, 2, 90.0, 40.0, 1.0, 3, 1500, 1525, +25, base - 30000, None),
    ]
    session = compute_session_summary(matches, session_gap_hours=4, now_ts=base + 7800)
    assert session is not None
    assert session.is_active is True
    assert len(session.matches) == 3
    assert session.wins == 1
    assert session.losses == 2
    assert session.net_elo_delta == -25
    assert session.current_loss_streak == 2


def test_format_lobby_report_escapes_html_and_splits() -> None:
    t1 = [_dummy_player("p1", "<script>&User1")]
    t2 = [_dummy_player("p2", "Enemy>2")]
    analysis = LobbyAnalysis(
        match_id="1-abc",
        status="ONGOING",
        competition_name="5v5 RANKED",
        faceit_url="https://www.faceit.com/en/cs2/room/1-abc",
        faction1_name="team_<1>",
        faction2_name="team_2",
        faction1_avg_elo=1500,
        faction2_avg_elo=1500,
        faction1_players=t1,
        faction2_players=t2,
        map_edges=[],
        picked_maps=["Mirage"],
        owner_side=1,
    )
    report = format_lobby_report(analysis)
    assert "&lt;script&gt;&amp;User1" in report
    assert "<script>" not in report
    chunks = split_html_message(report, max_len=200)
    assert all(len(c) <= 200 for c in chunks)


def test_format_records_message_with_peak_and_csgo() -> None:
    player = {
        "nickname": "delensive",
        "games": {
            "cs2": {"faceit_elo": 1787, "skill_level": 8},
            "csgo": {"faceit_elo": 2400, "skill_level": 10},
        },
    }
    cs2_stats = {"lifetime": {"Matches": "350", "Wins": "190", "Win Rate %": "54.3", "Longest Win Streak": "8"}}
    csgo_stats = {"lifetime": {"Matches": "1200", "Win Rate %": "55.0", "Average K/D Ratio": "1.22", "Longest Win Streak": "11"}}
    recent_items = [
        {"stats": {"Map": "de_mirage", "Score": "13:9", "Kills": "31", "Deaths": "14", "ADR": "118.4", "Headshots %": "61"}},
        {"stats": {"Map": "de_nuke", "Score": "10:13", "Kills": "15", "Deaths": "18", "ADR": "72.0", "Headshots %": "40"}},
    ]
    msg = format_records_message(
        player,
        cs2_stats,
        csgo_stats,
        recent_items,
        peak_elo=2400,
    )
    assert "Макс. ELO за всё время: <b>2400</b>" in msg
    assert "31" in msg
    assert "118.4" in msg
    assert "Архив CS:GO" in msg
    assert "1200" in msg

    profile_msg = format_profile_message(
        player,
        cs2_stats,
        summarize_recent_matches([]),
        peak_elo=2400,
    )
    assert "Макс. ELO за всё время: <b>2400</b>" in profile_msg
