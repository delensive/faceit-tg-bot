"""Analytics, lobby evaluation, map veto scoring, and Telegram HTML formatters."""

from __future__ import annotations

import html
import re
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any

from bot.db import EncounterSummary, PlayerNote, StoredMatch

# Official FACEIT CS2 level lower-bound thresholds (Levels 1-10)
LEVEL_THRESHOLDS: list[tuple[int, int, int | None]] = [
    (1, 100, 500),
    (2, 501, 750),
    (3, 751, 900),
    (4, 901, 1050),
    (5, 1051, 1200),
    (6, 1201, 1350),
    (7, 1351, 1530),
    (8, 1531, 1750),
    (9, 1751, 2000),
    (10, 2001, None),
]

DEFAULT_CS2_MAPS: tuple[str, ...] = (
    "Mirage",
    "Inferno",
    "Dust2",
    "Ancient",
    "Anubis",
    "Nuke",
    "Train",
)

MAP_ALIASES: dict[str, str] = {
    "de_mirage": "Mirage",
    "mirage": "Mirage",
    "de_inferno": "Inferno",
    "inferno": "Inferno",
    "de_dust2": "Dust2",
    "dust2": "Dust2",
    "dust ii": "Dust2",
    "de_ancient": "Ancient",
    "ancient": "Ancient",
    "de_anubis": "Anubis",
    "anubis": "Anubis",
    "de_nuke": "Nuke",
    "nuke": "Nuke",
    "de_train": "Train",
    "train": "Train",
    "de_overpass": "Overpass",
    "overpass": "Overpass",
    "de_vertigo": "Vertigo",
    "vertigo": "Vertigo",
    "de_cache": "Cache",
    "cache": "Cache",
}

TAG_LABELS: dict[str, str] = {
    "good": "👍 Надёжный",
    "carry": "🎯 Сильный",
    "toxic": "⚠️ Токсик",
    "sus": "👀 Подозрительный",
    "note": "📝 Заметка",
}

_MATCH_URL_RE = re.compile(
    r"(?:faceit\.com/(?:[a-z]{2}/)?(?:cs2|csgo)/room/|/room/|^)"
    r"([0-9]+-[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}|"
    r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12})",
    re.IGNORECASE,
)


def to_float(value: Any, default: float = 0.0) -> float:
    if value is None:
        return default
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).strip().replace("%", "").replace(",", ".")
    if not text:
        return default
    try:
        return float(text)
    except ValueError:
        return default


def to_int(value: Any, default: int = 0) -> int:
    return int(round(to_float(value, float(default))))


def normalize_map_name(raw_name: str | None) -> str:
    if not raw_name:
        return "Unknown"
    cleaned = raw_name.strip()
    key = cleaned.lower()
    if key in MAP_ALIASES:
        return MAP_ALIASES[key]
    if key.startswith("de_"):
        return cleaned[3:].capitalize()
    return cleaned.capitalize()


def extract_match_id(text: str) -> str | None:
    cleaned = text.strip()
    match = _MATCH_URL_RE.search(cleaned)
    if match:
        return match.group(1)
    return None


def elo_progress_text(elo: int | None) -> str:
    if elo is None:
        return "ELO неизвестен"
    for lvl, low, high in LEVEL_THRESHOLDS:
        if high is None or elo <= high:
            if high is None:
                return f"Уровень 10 (максимальный ранг, +{elo - low} выше порога)"
            next_elo = high + 1
            diff = next_elo - elo
            return f"до {lvl + 1} ур. осталось {diff} ELO ({next_elo})"
    return ""


def format_timestamp(ts: int, tz_offset_hours: int = 3) -> str:
    tz = timezone(timedelta(hours=tz_offset_hours))
    dt = datetime.fromtimestamp(ts, tz=tz)
    return dt.strftime("%d.%m %H:%M")


def tag_badge(tag: str) -> str:
    return TAG_LABELS.get(tag, TAG_LABELS["note"])


@dataclass(slots=True)
class MapStat:
    map_name: str
    matches: int
    wins: int
    win_rate: float
    kd_ratio: float
    hs_pct: float


@dataclass(slots=True)
class RecentForm:
    matches_count: int
    wins: int
    win_rate: float
    kd_ratio: float
    avg_kills: float
    avg_deaths: float
    avg_adr: float
    avg_kr: float
    avg_hs: float
    streak_count: int
    streak_is_win: bool
    form_icons: str
    recent_match_results: dict[str, str] = field(default_factory=dict)


@dataclass(slots=True)
class LobbyPlayerAnalysis:
    player_id: str
    nickname: str
    elo: int | None
    skill_level: int | None
    career_matches: int
    career_win_rate: float
    career_kd: float
    career_hs: float
    recent: RecentForm
    map_stats: dict[str, MapStat]
    stack_label: str | None = None
    is_smurf_suspect: bool = False
    note: PlayerNote | None = None
    encounter: EncounterSummary | None = None


@dataclass(slots=True)
class MapEdge:
    map_name: str
    team1_wr: float
    team1_games: int
    team2_wr: float
    team2_games: int
    edge: float  # team1_wr - team2_wr (positive favors team1)


@dataclass(slots=True)
class LobbyAnalysis:
    match_id: str
    status: str
    competition_name: str
    faceit_url: str
    faction1_name: str
    faction2_name: str
    faction1_avg_elo: int
    faction2_avg_elo: int
    faction1_players: list[LobbyPlayerAnalysis]
    faction2_players: list[LobbyPlayerAnalysis]
    map_edges: list[MapEdge]
    picked_maps: list[str]
    owner_side: int | None  # 1, 2, or None


@dataclass(slots=True)
class SessionSummary:
    is_active: bool
    matches: list[StoredMatch]
    wins: int
    losses: int
    net_elo_delta: int | None
    avg_kd: float
    avg_adr: float
    avg_hs: float
    current_loss_streak: int
    started_at: int
    last_match_at: int


def extract_cs2_profile_numbers(player_payload: dict[str, Any]) -> tuple[int | None, int | None]:
    games = player_payload.get("games") or {}
    cs2 = games.get("cs2") or {}
    elo = cs2.get("faceit_elo")
    lvl = cs2.get("skill_level")
    return (int(elo) if elo is not None else None, int(lvl) if lvl is not None else None)


def parse_map_stats(stats_payload: dict[str, Any] | None) -> list[MapStat]:
    if not stats_payload:
        return []
    segments = stats_payload.get("segments") or []
    map_segments = [s for s in segments if str(s.get("type", "")).lower() == "map"]
    preferred = [s for s in map_segments if "5v5" in str(s.get("mode", "")).lower()]
    target_segments = preferred if preferred else map_segments

    aggregated: dict[str, dict[str, float]] = {}
    for seg in target_segments:
        map_name = normalize_map_name(seg.get("label"))
        st = seg.get("stats") or {}
        matches = to_int(st.get("Matches"))
        if matches <= 0:
            continue
        wins = to_int(st.get("Wins"))
        kd = to_float(st.get("Average K/D Ratio") or st.get("K/D Ratio"))
        hs = to_float(st.get("Average Headshots %"))
        bucket = aggregated.setdefault(
            map_name,
            {"matches": 0.0, "wins": 0.0, "kd_weighted": 0.0, "hs_weighted": 0.0},
        )
        bucket["matches"] += matches
        bucket["wins"] += wins
        bucket["kd_weighted"] += kd * matches
        bucket["hs_weighted"] += hs * matches

    result: list[MapStat] = []
    for map_name, b in aggregated.items():
        m = int(b["matches"])
        w = int(b["wins"])
        result.append(
            MapStat(
                map_name=map_name,
                matches=m,
                wins=w,
                win_rate=(w / m * 100.0) if m > 0 else 0.0,
                kd_ratio=(b["kd_weighted"] / m) if m > 0 else 0.0,
                hs_pct=(b["hs_weighted"] / m) if m > 0 else 0.0,
            )
        )
    result.sort(key=lambda item: (item.matches, item.win_rate), reverse=True)
    return result


def summarize_recent_matches(items: list[dict[str, Any]]) -> RecentForm:
    if not items:
        return RecentForm(
            matches_count=0,
            wins=0,
            win_rate=0.0,
            kd_ratio=0.0,
            avg_kills=0.0,
            avg_deaths=0.0,
            avg_adr=0.0,
            avg_kr=0.0,
            avg_hs=0.0,
            streak_count=0,
            streak_is_win=True,
            form_icons="нет данных",
        )

    total_kills = 0
    total_deaths = 0
    total_adr = 0.0
    adr_count = 0
    total_kr = 0.0
    total_hs = 0.0
    wins = 0
    results_seq: list[bool] = []
    recent_match_results: dict[str, str] = {}

    for item in items:
        st = item.get("stats") or {}
        is_win = str(st.get("Result", "0")).strip() == "1"
        results_seq.append(is_win)
        if is_win:
            wins += 1

        mid = item.get("match_id")
        if mid:
            recent_match_results[str(mid)] = "1" if is_win else "0"

        total_kills += to_int(st.get("Kills"))
        total_deaths += to_int(st.get("Deaths"))
        adr = to_float(st.get("ADR"), default=-1.0)
        if adr >= 0:
            total_adr += adr
            adr_count += 1
        total_kr += to_float(st.get("K/R Ratio") or st.get("K/R Rate"))
        total_hs += to_float(st.get("Headshots %"))

    n = len(items)
    first_res = results_seq[0]
    streak = 0
    for r in results_seq:
        if r == first_res:
            streak += 1
        else:
            break

    icons = "".join("✅" if r else "❌" for r in results_seq[:5])
    kd = (total_kills / total_deaths) if total_deaths > 0 else float(total_kills)

    return RecentForm(
        matches_count=n,
        wins=wins,
        win_rate=wins / n * 100.0,
        kd_ratio=kd,
        avg_kills=total_kills / n,
        avg_deaths=total_deaths / n,
        avg_adr=(total_adr / adr_count) if adr_count > 0 else 0.0,
        avg_kr=total_kr / n,
        avg_hs=total_hs / n,
        streak_count=streak,
        streak_is_win=first_res,
        form_icons=icons,
        recent_match_results=recent_match_results,
    )


def detect_stacks(
    players: list[LobbyPlayerAnalysis],
    current_match_id: str,
) -> None:
    """Annotate players who likely queued together based on shared recent match IDs."""
    n = len(players)
    adj: dict[int, set[int]] = {i: set() for i in range(n)}

    for i in range(n):
        m_i = {
            mid: res
            for mid, res in players[i].recent.recent_match_results.items()
            if mid != current_match_id
        }
        if not m_i:
            continue
        for j in range(i + 1, n):
            m_j = players[j].recent.recent_match_results
            shared_same_result = sum(
                1 for mid, res in m_i.items() if mid in m_j and m_j[mid] == res
            )
            if shared_same_result >= 2:
                adj[i].add(j)
                adj[j].add(i)

    visited: set[int] = set()
    group_idx = 0
    labels = ["Пати A", "Пати B", "Пати C"]
    for i in range(n):
        if i in visited or not adj[i]:
            continue
        comp: list[int] = []
        queue = [i]
        visited.add(i)
        while queue:
            cur = queue.pop()
            comp.append(cur)
            for nxt in adj[cur]:
                if nxt not in visited:
                    visited.add(nxt)
                    queue.append(nxt)
        if len(comp) >= 2:
            label = labels[group_idx] if group_idx < len(labels) else f"Пати {group_idx + 1}"
            group_idx += 1
            for idx in comp:
                players[idx].stack_label = label


def _team_map_strength(players: list[LobbyPlayerAnalysis], map_name: str) -> tuple[float, int]:
    """Return Bayesian-smoothed team winrate % on a map and total map games played."""
    prior_weight = 5.0
    weighted_sum = 0.0
    weight_total = 0.0
    total_games = 0

    for player in players:
        st = player.map_stats.get(map_name)
        if st and st.matches > 0:
            games = st.matches
            total_games += games
            smoothed_wr = ((st.win_rate * games) + (50.0 * prior_weight)) / (games + prior_weight)
            w = float(min(games, 35) + 2)
        else:
            smoothed_wr = 50.0
            w = 1.0
        weighted_sum += smoothed_wr * w
        weight_total += w

    return (weighted_sum / weight_total if weight_total > 0 else 50.0), total_games


def analyze_map_pool(
    match_payload: dict[str, Any],
    faction1_players: list[LobbyPlayerAnalysis],
    faction2_players: list[LobbyPlayerAnalysis],
) -> tuple[list[MapEdge], list[str]]:
    voting_map = (match_payload.get("voting") or {}).get("map") or {}
    entities = voting_map.get("entities") or []
    picked_raw = voting_map.get("pick") or []

    candidate_maps: list[str] = []
    seen: set[str] = set()

    for ent in entities:
        name = normalize_map_name(ent.get("name") or ent.get("class_name") or ent.get("guid"))
        if name != "Unknown" and name not in seen:
            seen.add(name)
            candidate_maps.append(name)

    if not candidate_maps:
        for m in DEFAULT_CS2_MAPS:
            if m not in seen:
                seen.add(m)
                candidate_maps.append(m)

    picked_maps = [normalize_map_name(m) for m in picked_raw]

    edges: list[MapEdge] = []
    for map_name in candidate_maps:
        t1_wr, t1_games = _team_map_strength(faction1_players, map_name)
        t2_wr, t2_games = _team_map_strength(faction2_players, map_name)
        edges.append(
            MapEdge(
                map_name=map_name,
                team1_wr=t1_wr,
                team1_games=t1_games,
                team2_wr=t2_wr,
                team2_games=t2_games,
                edge=t1_wr - t2_wr,
            )
        )
    edges.sort(key=lambda e: e.edge, reverse=True)
    return edges, picked_maps


def compute_session_summary(
    matches: list[StoredMatch],
    *,
    session_gap_hours: int = 4,
    now_ts: int | None = None,
) -> SessionSummary | None:
    if not matches:
        return None
    now = now_ts if now_ts is not None else int(time.time())
    gap_sec = session_gap_hours * 3600

    # Matches arrive sorted newest-first
    session_matches = [matches[0]]
    for prev, cur in zip(matches, matches[1:]):
        if (prev.finished_at - cur.finished_at) <= gap_sec:
            session_matches.append(cur)
        else:
            break

    is_active = (now - session_matches[0].finished_at) <= gap_sec
    wins = sum(1 for m in session_matches if m.result == 1)
    losses = len(session_matches) - wins

    deltas = [m.elo_delta for m in session_matches if m.elo_delta is not None]
    net_delta = sum(deltas) if deltas else None

    total_k = sum(m.kills for m in session_matches)
    total_d = sum(m.deaths for m in session_matches)
    avg_kd = (total_k / total_d) if total_d > 0 else float(total_k)
    avg_adr = sum(m.adr for m in session_matches) / len(session_matches)
    avg_hs = sum(m.hs_pct for m in session_matches) / len(session_matches)

    loss_streak = 0
    for m in session_matches:
        if m.result == 0:
            loss_streak += 1
        else:
            break

    return SessionSummary(
        is_active=is_active,
        matches=session_matches,
        wins=wins,
        losses=losses,
        net_elo_delta=net_delta,
        avg_kd=avg_kd,
        avg_adr=avg_adr,
        avg_hs=avg_hs,
        current_loss_streak=loss_streak,
        started_at=session_matches[-1].finished_at,
        last_match_at=session_matches[0].finished_at,
    )


def format_profile_message(
    player_payload: dict[str, Any],
    stats_payload: dict[str, Any] | None,
    recent_form: RecentForm,
    elo_goal: int | None = None,
    peak_elo: int | None = None,
) -> str:
    nick = html.escape(str(player_payload.get("nickname", "Unknown")))
    country = str(player_payload.get("country", "")).upper()
    elo, lvl = extract_cs2_profile_numbers(player_payload)
    lifetime = (stats_payload or {}).get("lifetime") or {}

    career_matches = to_int(lifetime.get("Matches"))
    career_wr = to_float(lifetime.get("Win Rate %"))
    career_kd = to_float(lifetime.get("Average K/D Ratio") or lifetime.get("K/D Ratio"))
    career_hs = to_float(lifetime.get("Average Headshots %"))
    best_streak = to_int(lifetime.get("Longest Win Streak"))

    lines = [
        f"🎮 <b>{nick}</b>" + (f" [{country}]" if country else ""),
        f"⭐ Уровень: <b>{lvl if lvl is not None else '?'}</b> | ELO: <b>{elo if elo is not None else '?'}</b>",
    ]
    if peak_elo is not None:
        effective_peak = max(peak_elo, elo) if elo is not None else peak_elo
        lines.append(f"🏔 Макс. ELO за всё время: <b>{effective_peak}</b>")
    if elo is not None:
        lines.append(f"<i>{html.escape(elo_progress_text(elo))}</i>")
        if elo_goal is not None:
            diff = elo_goal - elo
            if diff <= 0:
                lines.append(f"🏆 Цель <b>{elo_goal} ELO</b> достигнута!")
            else:
                lines.append(f"🎯 До цели ({elo_goal} ELO): <b>{diff}</b>")

    lines.extend(
        [
            "",
            "<b>За всю карьеру CS2:</b>",
            f"• Матчи: <b>{career_matches}</b> | WR: <b>{career_wr:.1f}%</b>",
            f"• K/D: <b>{career_kd:.2f}</b> | HS: <b>{career_hs:.0f}%</b> | Макс. серия: <b>{best_streak}W</b>",
        ]
    )

    if recent_form.matches_count > 0:
        streak_tag = (
            f"🔥 {recent_form.streak_count}W"
            if recent_form.streak_is_win
            else f"❄️ {recent_form.streak_count}L"
        )
        lines.extend(
            [
                "",
                f"<b>Форма (последние {recent_form.matches_count} игр):</b>",
                f"• Серия: {recent_form.form_icons} ({streak_tag})",
                f"• WR: <b>{recent_form.win_rate:.0f}%</b> | K/D: <b>{recent_form.kd_ratio:.2f}</b> | Avg Kills: <b>{recent_form.avg_kills:.1f}</b>",
                f"• ADR: <b>{recent_form.avg_adr:.1f}</b> | K/R: <b>{recent_form.avg_kr:.2f}</b> | HS: <b>{recent_form.avg_hs:.0f}%</b>",
            ]
        )

    return "\n".join(lines)


def _format_team_block(
    title: str,
    avg_elo: int,
    players: list[LobbyPlayerAnalysis],
    is_owner_team: bool,
) -> list[str]:
    marker = " (Твоя команда)" if is_owner_team else ""
    lines = [f"<b>{html.escape(title)}{marker}</b> — ср. ELO: <b>{avg_elo}</b>"]

    for p in players:
        nick = html.escape(p.nickname)
        lvl_str = f"[{p.skill_level}]" if p.skill_level is not None else "[?]"
        elo_str = str(p.elo) if p.elo is not None else "?"
        flags: list[str] = []
        if p.stack_label:
            flags.append(p.stack_label)
        if p.is_smurf_suspect:
            flags.append("🚨Смурф?")

        flag_str = f" <i>({', '.join(flags)})</i>" if flags else ""
        if p.recent.matches_count > 0:
            stats_line = (
                f"WR {p.recent.win_rate:.0f}% | K/D {p.recent.kd_ratio:.2f} | "
                f"ADR {p.recent.avg_adr:.0f} | {p.recent.form_icons}"
            )
        elif p.career_matches > 0:
            stats_line = f"Карьера: {p.career_matches} игр, WR {p.career_win_rate:.0f}%, K/D {p.career_kd:.2f}"
        else:
            stats_line = "нет статистики CS2"

        lines.append(f"• {lvl_str} <b>{nick}</b> ({elo_str}){flag_str}")
        lines.append(f"   <code>{stats_line}</code>")

        if p.encounter and p.encounter.total > 0:
            enc = p.encounter
            parts: list[str] = []
            if enc.with_me:
                parts.append(f"вместе {enc.with_me} ({enc.wins_with_me}W)")
            if enc.against_me:
                parts.append(f"против {enc.against_me} ({enc.wins_against_me}W)")
            lines.append(f"   🤝 Играли ранее: {', '.join(parts)}")

        if p.note:
            lines.append(
                f"   {tag_badge(p.note.tag)}: <i>{html.escape(p.note.note_text)}</i>"
            )

    return lines


def format_lobby_report(analysis: LobbyAnalysis) -> str:
    header = [
        f"🔍 <b>Разбор матча</b> — <code>{html.escape(analysis.status)}</code>",
        f"🏆 {html.escape(analysis.competition_name)}",
        "",
    ]

    t1_lines = _format_team_block(
        analysis.faction1_name,
        analysis.faction1_avg_elo,
        analysis.faction1_players,
        is_owner_team=(analysis.owner_side == 1),
    )
    t2_lines = _format_team_block(
        analysis.faction2_name,
        analysis.faction2_avg_elo,
        analysis.faction2_players,
        is_owner_team=(analysis.owner_side == 2),
    )

    # Orient map advice toward the owner's team if present, else faction1
    flip = analysis.owner_side == 2
    oriented: list[tuple[str, float, float, int, float, int]] = []
    for e in analysis.map_edges:
        if flip:
            oriented.append(
                (e.map_name, e.team2_wr, e.team2_games, e.team1_wr, e.team1_games, -e.edge)
            )
        else:
            oriented.append(
                (e.map_name, e.team1_wr, e.team1_games, e.team2_wr, e.team2_games, e.edge)
            )
    oriented.sort(key=lambda item: item[5], reverse=True)

    map_lines = ["", "🗺 <b>Аналитика карт:</b>"]
    if analysis.picked_maps:
        map_lines.append(f"Выбрана карта: <b>{', '.join(analysis.picked_maps)}</b>")

    for name, my_wr, my_g, op_wr, op_g, edge in oriented:
        sign = "+" if edge >= 0 else ""
        icon = "🟢" if edge >= 3 else ("🔴" if edge <= -3 else "🟡")
        map_lines.append(
            f"{icon} <b>{html.escape(name)}</b>: {my_wr:.0f}% ({my_g}г) vs {op_wr:.0f}% ({op_g}г) [<code>{sign}{edge:.1f}%</code>]"
        )

    if len(oriented) >= 2 and not analysis.picked_maps:
        best = [m[0] for m in oriented[:2]]
        worst = [m[0] for m in oriented[-2:]]
        ref_label = "для твоей команды" if analysis.owner_side else f"для {html.escape(analysis.faction1_name)}"
        map_lines.append("")
        map_lines.append(f"💡 <b>Совет ({ref_label}):</b>")
        map_lines.append(f"• Оставлять/пикать: <b>{', '.join(best)}</b>")
        map_lines.append(f"• Банить в первую очередь: <b>{', '.join(reversed(worst))}</b>")

    return "\n".join([*header, *t1_lines, "", *t2_lines, *map_lines])


def format_post_match_message(
    match: StoredMatch,
    *,
    tz_offset_hours: int = 3,
    is_new_alert: bool = True,
) -> str:
    res_emoji = "✅ ПОБЕДА" if match.result == 1 else "❌ ПОРАЖЕНИЕ"
    elo_part = ""
    if match.elo_after is not None:
        if match.elo_delta is not None:
            sign = "+" if match.elo_delta >= 0 else ""
            elo_part = f" | ELO: <b>{match.elo_after}</b> (<b>{sign}{match.elo_delta}</b>)"
        else:
            elo_part = f" | ELO: <b>{match.elo_after}</b>"

    title = "🔔 <b>Матч завершён!</b>" if is_new_alert else "📜 <b>Карточка матча</b>"
    kd = (match.kills / match.deaths) if match.deaths > 0 else float(match.kills)

    return "\n".join(
        [
            title,
            f"{res_emoji} — <b>{html.escape(match.map_name)}</b> (<code>{html.escape(match.score)}</code>){elo_part}",
            f"🕒 {format_timestamp(match.finished_at, tz_offset_hours)}",
            "",
            f"• K-D-A: <b>{match.kills}-{match.deaths}-{match.assists}</b> (K/D <b>{kd:.2f}</b>)",
            f"• ADR: <b>{match.adr:.1f}</b> | HS: <b>{match.hs_pct:.0f}%</b> | K/R: <b>{match.kr_ratio:.2f}</b> | MVP: <b>{match.mvps}</b>",
        ]
    )


def format_scoreboard_text(
    match_id: str,
    scoreboard: dict[str, Any],
) -> str:
    rounds = scoreboard.get("rounds") or []
    if not rounds:
        return "Подробный скорборд для этого матча пока недоступен."

    lines = [f"📋 <b>Скорборд матча</b> <code>{html.escape(match_id[:16])}</code>"]
    for r_idx, rnd in enumerate(rounds, start=1):
        rs = rnd.get("round_stats") or {}
        map_name = normalize_map_name(rs.get("Map"))
        score = html.escape(str(rs.get("Score", "?")))
        if len(rounds) > 1:
            lines.append(f"\n<b>Карта {r_idx}: {map_name} ({score})</b>")
        else:
            lines.append(f"🗺 <b>{map_name}</b> — <code>{score}</code>")

        for team in rnd.get("teams") or []:
            t_stats = team.get("team_stats") or {}
            t_name = html.escape(str(t_stats.get("Team", "Team")))
            win_mark = " 🏆" if str(t_stats.get("Team Win", "0")) == "1" else ""
            lines.append(f"\n<b>{t_name}{win_mark}</b>")
            players = sorted(
                team.get("players") or [],
                key=lambda p: to_int((p.get("player_stats") or {}).get("Kills")),
                reverse=True,
            )
            for pl in players:
                ps = pl.get("player_stats") or {}
                nick = html.escape(str(pl.get("nickname", "?")))
                k = to_int(ps.get("Kills"))
                d = to_int(ps.get("Deaths"))
                a = to_int(ps.get("Assists"))
                adr = to_float(ps.get("ADR"))
                hs = to_int(ps.get("Headshots %"))
                lines.append(f"• <b>{nick}</b>: <code>{k}-{d}-{a}</code> | ADR {adr:.0f} | HS {hs}%")

    return "\n".join(lines)


def format_records_message(
    player_payload: dict[str, Any],
    cs2_stats: dict[str, Any] | None,
    csgo_stats: dict[str, Any] | None,
    recent_cs2_items: list[dict[str, Any]],
    *,
    peak_elo: int | None,
) -> str:
    nick = html.escape(str(player_payload.get("nickname", "Unknown")))
    games = player_payload.get("games") or {}
    cs2_elo, cs2_lvl = extract_cs2_profile_numbers(player_payload)
    csgo_meta = games.get("csgo") or {}
    csgo_elo = csgo_meta.get("faceit_elo")
    csgo_lvl = csgo_meta.get("skill_level")

    effective_peak = peak_elo
    if cs2_elo is not None and (effective_peak is None or cs2_elo > effective_peak):
        effective_peak = cs2_elo

    lines = [f"🏆 <b>Рекорды и история — {nick}</b>", ""]
    lines.append("<b>ELO и пиковый рейтинг (CS2):</b>")
    lines.append(
        f"• Сейчас: <b>{cs2_elo if cs2_elo is not None else '?'} ELO</b> "
        f"(Ур. <b>{cs2_lvl if cs2_lvl is not None else '?'}</b>)"
    )
    if effective_peak is not None:
        lines.append(f"• Макс. ELO за всё время: <b>{effective_peak}</b>")
    lines.append(
        "<i>ℹ️ Официальный FACEIT API отдаёт только текущий ELO без архивного пика — "
        "задать свой прошлый рекорд можно кнопкой ниже, а новые рекорды обновятся сами.</i>"
    )

    lifetime_cs2 = (cs2_stats or {}).get("lifetime") or {}
    cs2_matches = to_int(lifetime_cs2.get("Matches"))
    cs2_wins = to_int(lifetime_cs2.get("Wins"))
    cs2_wr = to_float(lifetime_cs2.get("Win Rate %"))
    cs2_streak = to_int(lifetime_cs2.get("Longest Win Streak"))

    lines.extend(
        [
            "",
            "<b>Карьера CS2 (вся история):</b>",
            f"• Матчи: <b>{cs2_matches}</b> (Побед: <b>{cs2_wins}</b>, WR <b>{cs2_wr:.1f}%</b>)",
            f"• Рекордная серия побед: <b>{cs2_streak}W</b>",
        ]
    )

    if recent_cs2_items:
        best_kills: tuple[int, str, str] | None = None
        best_kd: tuple[float, str, str] | None = None
        best_adr: tuple[float, str, str] | None = None
        best_hs: tuple[float, str, str] | None = None

        for item in recent_cs2_items:
            st = item.get("stats") or {}
            map_name = normalize_map_name(st.get("Map"))
            score = str(st.get("Score", "?"))
            kills = to_int(st.get("Kills"))
            deaths = to_int(st.get("Deaths"))
            kd = (kills / deaths) if deaths > 0 else float(kills)
            adr = to_float(st.get("ADR"))
            hs = to_float(st.get("Headshots %"))

            if best_kills is None or kills > best_kills[0]:
                best_kills = (kills, map_name, score)
            if best_kd is None or kd > best_kd[0]:
                best_kd = (kd, map_name, score)
            if best_adr is None or adr > best_adr[0]:
                best_adr = (adr, map_name, score)
            if best_hs is None or hs > best_hs[0]:
                best_hs = (hs, map_name, score)

        lines.append("")
        lines.append(f"<b>Лучшие матчи (из последних {len(recent_cs2_items)} игр CS2):</b>")
        if best_kills:
            lines.append(
                f"• Макс. фрагов: <b>{best_kills[0]}</b> "
                f"({html.escape(best_kills[1])} {html.escape(best_kills[2])})"
            )
        if best_kd:
            lines.append(
                f"• Лучший K/D: <b>{best_kd[0]:.2f}</b> "
                f"({html.escape(best_kd[1])} {html.escape(best_kd[2])})"
            )
        if best_adr and best_adr[0] > 0:
            lines.append(
                f"• Лучший ADR: <b>{best_adr[0]:.1f}</b> "
                f"({html.escape(best_adr[1])} {html.escape(best_adr[2])})"
            )
        if best_hs and best_hs[0] > 0:
            lines.append(
                f"• Макс. HS%: <b>{best_hs[0]:.0f}%</b> "
                f"({html.escape(best_hs[1])} {html.escape(best_hs[2])})"
            )

    lifetime_csgo = (csgo_stats or {}).get("lifetime") or {}
    csgo_matches = to_int(lifetime_csgo.get("Matches"))
    if csgo_matches > 0 or csgo_elo is not None:
        csgo_wr = to_float(lifetime_csgo.get("Win Rate %"))
        csgo_kd = to_float(lifetime_csgo.get("Average K/D Ratio") or lifetime_csgo.get("K/D Ratio"))
        csgo_streak = to_int(lifetime_csgo.get("Longest Win Streak"))
        lines.extend(["", "<b>Архив CS:GO:</b>"])
        if csgo_elo is not None:
            lines.append(
                f"• Финальный рейтинг CS:GO: <b>{csgo_elo} ELO</b> (Ур. <b>{csgo_lvl or '?'}</b>)"
            )
        if csgo_matches > 0:
            lines.append(
                f"• Матчи: <b>{csgo_matches}</b> | WR: <b>{csgo_wr:.1f}%</b> | "
                f"K/D: <b>{csgo_kd:.2f}</b> | Серия: <b>{csgo_streak}W</b>"
            )

    return "\n".join(lines)
