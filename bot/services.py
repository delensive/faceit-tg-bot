"""Shared application services coordinating FACEIT API, analytics, and SQLite."""

from __future__ import annotations

import asyncio
import json
import time
from typing import Any

from bot.analytics import (
    LobbyAnalysis,
    LobbyPlayerAnalysis,
    analyze_map_pool,
    detect_stacks,
    extract_cs2_profile_numbers,
    normalize_map_name,
    parse_map_stats,
    summarize_recent_matches,
    to_float,
    to_int,
)
from bot.db import Database, StoredMatch
from bot.faceit_client import FaceitClient, FaceitNotFoundError


def split_html_message(text: str, max_len: int = 3900) -> list[str]:
    """Split long HTML messages safely at line breaks."""
    if len(text) <= max_len:
        return [text]
    chunks: list[str] = []
    current_lines: list[str] = []
    current_len = 0

    for line in text.splitlines():
        addition = len(line) + 1
        if current_lines and current_len + addition > max_len:
            chunks.append("\n".join(current_lines))
            current_lines = [line]
            current_len = len(line)
        else:
            current_lines.append(line)
            current_len += addition

    if current_lines:
        chunks.append("\n".join(current_lines))
    return chunks


def _extract_match_data_for_player(
    owner_player_id: str,
    match_id: str,
    stats_payload: dict[str, Any] | None,
    match_payload: dict[str, Any] | None,
    *,
    elo_before: int | None = None,
    elo_after: int | None = None,
    elo_delta: int | None = None,
    finished_at_fallback: int = 0,
) -> tuple[StoredMatch, list[tuple[str, str, str]]] | None:
    """Build StoredMatch and participant rows from FACEIT match stats."""
    if not stats_payload:
        return None
    rounds = stats_payload.get("rounds") or []
    if not rounds:
        return None

    # Aggregate owner's stats across rounds (usually 1 map, or BO3)
    owner_team_id: str | None = None
    total_kills = 0
    total_deaths = 0
    total_assists = 0
    total_mvps = 0
    adr_sum = 0.0
    hs_sum = 0.0
    kr_sum = 0.0
    maps_counted = 0
    owner_won = 0
    participants_map: dict[str, tuple[str, str]] = {}

    for rnd in rounds:
        teams = rnd.get("teams") or []
        for team in teams:
            for player in team.get("players") or []:
                if player.get("player_id") == owner_player_id:
                    owner_team_id = str(team.get("team_id", ""))
                    ps = player.get("player_stats") or {}
                    total_kills += to_int(ps.get("Kills"))
                    total_deaths += to_int(ps.get("Deaths"))
                    total_assists += to_int(ps.get("Assists"))
                    total_mvps += to_int(ps.get("MVPs"))
                    adr_sum += to_float(ps.get("ADR"))
                    hs_sum += to_float(ps.get("Headshots %"))
                    kr_sum += to_float(ps.get("K/R Ratio") or ps.get("K/R Rate"))
                    owner_won = 1 if str(ps.get("Result", "0")) == "1" else 0
                    maps_counted += 1

        # Second pass with owner_team_id known to label ally vs enemy
        for team in teams:
            side = "ally" if str(team.get("team_id", "")) == owner_team_id else "enemy"
            for player in team.get("players") or []:
                pid = str(player.get("player_id", ""))
                nick = str(player.get("nickname", "?"))
                if pid and pid != owner_player_id:
                    participants_map[pid] = (nick, side)

    if maps_counted == 0:
        return None

    first_rs = rounds[0].get("round_stats") or {}
    if len(rounds) == 1:
        map_name = normalize_map_name(first_rs.get("Map"))
        score = str(first_rs.get("Score", "?")).replace("/", ":").strip()
    else:
        map_name = f"BO{len(rounds)} (" + ", ".join(
            normalize_map_name((r.get("round_stats") or {}).get("Map")) for r in rounds
        ) + ")"
        score = " | ".join(
            str((r.get("round_stats") or {}).get("Score", "?")) for r in rounds
        )

    finished_at = finished_at_fallback or to_int((match_payload or {}).get("finished_at")) or int(time.time())
    if len(rounds) > 1 and match_payload:
        results = match_payload.get("results") or {}
        winner_key = results.get("winner")
        teams_meta = match_payload.get("teams") or {}
        owner_faction_key = None
        for f_key, f_data in teams_meta.items():
            for pl in f_data.get("roster") or []:
                if pl.get("player_id") == owner_player_id:
                    owner_faction_key = f_key
        if winner_key and owner_faction_key:
            owner_won = 1 if winner_key == owner_faction_key else 0

    stored = StoredMatch(
        match_id=match_id,
        player_id=owner_player_id,
        map_name=map_name,
        score=score,
        result=owner_won,
        kills=total_kills,
        deaths=total_deaths,
        assists=total_assists,
        adr=adr_sum / maps_counted,
        hs_pct=hs_sum / maps_counted,
        kr_ratio=kr_sum / maps_counted,
        mvps=total_mvps,
        elo_before=elo_before,
        elo_after=elo_after,
        elo_delta=elo_delta,
        finished_at=finished_at,
        raw_scoreboard_json=json.dumps(stats_payload, ensure_ascii=False),
    )
    participants = [(pid, nick, side) for pid, (nick, side) in participants_map.items()]
    return stored, participants


async def seed_recent_matches(
    db: Database,
    faceit: FaceitClient,
    player_id: str,
    current_elo: int | None,
    *,
    limit: int = 12,
) -> str | None:
    """Quietly seed recent finished matches into SQLite on initial account link."""
    history = await faceit.get_player_history(player_id, limit=limit, use_cache=False)
    finished_items = [
        item for item in history
        if str(item.get("status", "FINISHED")).upper() == "FINISHED"
    ]
    if not finished_items:
        return None

    newest_match_id = str(finished_items[0].get("match_id", "")) or None

    async def _fetch_stats(item: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any] | None]:
        mid = str(item.get("match_id", ""))
        stats = await faceit.get_match_stats(mid)
        return item, stats

    fetched = await asyncio.gather(*(_fetch_stats(item) for item in finished_items))
    for idx, (item, stats) in enumerate(fetched):
        mid = str(item.get("match_id", ""))
        if not mid or await db.has_match(mid):
            continue
        elo_after = current_elo if idx == 0 else None
        built = _extract_match_data_for_player(
            player_id,
            mid,
            stats,
            item,
            elo_before=None,
            elo_after=elo_after,
            elo_delta=None,
            finished_at_fallback=to_int(item.get("finished_at")),
        )
        if built:
            stored, participants = built
            await db.save_match(stored, participants)

    return newest_match_id


async def fetch_and_store_single_match(
    db: Database,
    faceit: FaceitClient,
    owner_player_id: str,
    history_item: dict[str, Any],
    *,
    elo_before: int | None,
    elo_after: int | None,
    elo_delta: int | None,
) -> StoredMatch | None:
    """Fetch stats for a newly finished match and persist it."""
    mid = str(history_item.get("match_id", ""))
    if not mid:
        return None
    stats, match_meta = await asyncio.gather(
        faceit.get_match_stats(mid, use_cache=False),
        faceit.get_match(mid, use_cache=False),
    )
    built = _extract_match_data_for_player(
        owner_player_id,
        mid,
        stats,
        match_meta,
        elo_before=elo_before,
        elo_after=elo_after,
        elo_delta=elo_delta,
        finished_at_fallback=to_int(history_item.get("finished_at")),
    )
    if not built:
        return None
    stored, participants = built
    await db.save_match(stored, participants)
    return stored


async def _analyze_roster_player(
    faceit: FaceitClient,
    roster_entry: dict[str, Any],
) -> LobbyPlayerAnalysis:
    pid = str(roster_entry.get("player_id", ""))
    nick = str(roster_entry.get("nickname", "?"))
    fallback_lvl = roster_entry.get("game_skill_level")

    try:
        profile, stats_cs2, recent_items = await asyncio.gather(
            faceit.get_player_by_id(pid),
            faceit.get_player_stats_cs2(pid),
            faceit.get_player_recent_cs2_stats(pid, limit=20),
        )
    except FaceitNotFoundError:
        profile, stats_cs2, recent_items = {}, None, []

    elo, lvl = extract_cs2_profile_numbers(profile)
    if lvl is None and fallback_lvl is not None:
        lvl = int(fallback_lvl)

    lifetime = (stats_cs2 or {}).get("lifetime") or {}
    career_matches = to_int(lifetime.get("Matches"))
    career_wr = to_float(lifetime.get("Win Rate %"))
    career_kd = to_float(lifetime.get("Average K/D Ratio") or lifetime.get("K/D Ratio"))
    career_hs = to_float(lifetime.get("Average Headshots %"))

    recent = summarize_recent_matches(recent_items)
    maps = {m.map_name: m for m in parse_map_stats(stats_cs2)}

    is_smurf = (
        0 < career_matches <= 130
        and (
            (recent.matches_count >= 5 and (recent.win_rate >= 62.0 or recent.kd_ratio >= 1.35))
            or career_wr >= 62.0
        )
    )

    return LobbyPlayerAnalysis(
        player_id=pid,
        nickname=nick,
        elo=elo,
        skill_level=lvl,
        career_matches=career_matches,
        career_win_rate=career_wr,
        career_kd=career_kd,
        career_hs=career_hs,
        recent=recent,
        map_stats=maps,
        is_smurf_suspect=is_smurf,
    )


async def analyze_match_lobby(
    db: Database,
    faceit: FaceitClient,
    match_id: str,
    owner_player_id: str | None,
) -> LobbyAnalysis:
    """Fetch match room + 10 players and run full lobby, stack, map, and note analysis."""
    match_payload = await faceit.get_match(match_id, use_cache=False)
    teams = match_payload.get("teams") or {}
    f1 = teams.get("faction1") or {}
    f2 = teams.get("faction2") or {}

    r1 = f1.get("roster") or []
    r2 = f2.get("roster") or []

    f1_players, f2_players = await asyncio.gather(
        asyncio.gather(*(_analyze_roster_player(faceit, entry) for entry in r1)),
        asyncio.gather(*(_analyze_roster_player(faceit, entry) for entry in r2)),
    )

    f1_list = list(f1_players)
    f2_list = list(f2_players)

    detect_stacks(f1_list, match_id)
    detect_stacks(f2_list, match_id)

    all_players = f1_list + f2_list
    all_pids = [p.player_id for p in all_players]
    all_nicks = [p.nickname for p in all_players]

    encounters, notes = await asyncio.gather(
        db.get_encounters_for_players(owner_player_id, all_pids),
        db.get_notes_for_players(all_pids, all_nicks),
    )

    for p in all_players:
        p.encounter = encounters.get(p.player_id)
        p.note = notes.get(p.player_id) or notes.get(p.nickname.lower())

    owner_side: int | None = None
    if owner_player_id:
        if any(p.player_id == owner_player_id for p in f1_list):
            owner_side = 1
        elif any(p.player_id == owner_player_id for p in f2_list):
            owner_side = 2

    def _avg_elo(lst: list[LobbyPlayerAnalysis]) -> int:
        elos = [p.elo for p in lst if p.elo is not None]
        return round(sum(elos) / len(elos)) if elos else 0

    map_edges, picked_maps = analyze_map_pool(match_payload, f1_list, f2_list)

    return LobbyAnalysis(
        match_id=match_id,
        status=str(match_payload.get("status", "UNKNOWN")),
        competition_name=str(match_payload.get("competition_name", "CS2 Match")),
        faceit_url=str(
            match_payload.get("faceit_url", f"https://www.faceit.com/en/cs2/room/{match_id}")
        ).replace("{lang}", "en"),
        faction1_name=str(f1.get("name") or f1.get("nickname") or "Team 1"),
        faction2_name=str(f2.get("name") or f2.get("nickname") or "Team 2"),
        faction1_avg_elo=_avg_elo(f1_list),
        faction2_avg_elo=_avg_elo(f2_list),
        faction1_players=f1_list,
        faction2_players=f2_list,
        map_edges=map_edges,
        picked_maps=picked_maps,
        owner_side=owner_side,
    )
