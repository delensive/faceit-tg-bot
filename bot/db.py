"""Async SQLite persistence for owner settings, match history, encounters, and notes."""

from __future__ import annotations

import json
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import aiosqlite


@dataclass(slots=True)
class OwnerProfile:
    telegram_id: int | None
    faceit_player_id: str | None
    faceit_nickname: str | None
    elo_goal: int | None
    peak_elo: int | None
    peak_elo_at: int | None
    last_known_elo: int | None
    last_seen_match_id: str | None
    notify_matches: bool
    tilt_threshold: int
    session_gap_hours: int


@dataclass(slots=True)
class StoredMatch:
    match_id: str
    player_id: str
    map_name: str
    score: str
    result: int
    kills: int
    deaths: int
    assists: int
    adr: float
    hs_pct: float
    kr_ratio: float
    mvps: int
    elo_before: int | None
    elo_after: int | None
    elo_delta: int | None
    finished_at: int
    raw_scoreboard_json: str | None


@dataclass(slots=True)
class PlayerNote:
    target_key: str
    target_player_id: str | None
    target_nickname: str
    tag: str
    note_text: str
    updated_at: int


@dataclass(slots=True)
class EncounterSummary:
    player_id: str
    total: int
    with_me: int
    against_me: int
    wins_with_me: int
    wins_against_me: int
    last_seen_at: int


class Database:
    """Thin async wrapper over SQLite for the personal FACEIT bot."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self._conn: aiosqlite.Connection | None = None

    @property
    def conn(self) -> aiosqlite.Connection:
        if self._conn is None:
            raise RuntimeError("Database is not connected")
        return self._conn

    async def connect(self) -> None:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = await aiosqlite.connect(self.db_path)
        self._conn.row_factory = aiosqlite.Row
        await self._conn.execute("PRAGMA journal_mode=WAL;")
        await self._conn.execute("PRAGMA foreign_keys=ON;")
        await self._init_schema()

    async def close(self) -> None:
        if self._conn is not None:
            await self._conn.close()
            self._conn = None

    async def _init_schema(self) -> None:
        await self.conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS owner_profile (
                id INTEGER PRIMARY KEY CHECK (id = 1),
                telegram_id INTEGER,
                faceit_player_id TEXT,
                faceit_nickname TEXT,
                elo_goal INTEGER,
                peak_elo INTEGER,
                peak_elo_at INTEGER,
                last_known_elo INTEGER,
                last_seen_match_id TEXT,
                notify_matches INTEGER NOT NULL DEFAULT 1,
                tilt_threshold INTEGER NOT NULL DEFAULT 3,
                session_gap_hours INTEGER NOT NULL DEFAULT 4,
                updated_at INTEGER NOT NULL
            );

            CREATE TABLE IF NOT EXISTS match_history (
                match_id TEXT PRIMARY KEY,
                player_id TEXT NOT NULL,
                map_name TEXT NOT NULL,
                score TEXT NOT NULL,
                result INTEGER NOT NULL,
                kills INTEGER NOT NULL,
                deaths INTEGER NOT NULL,
                assists INTEGER NOT NULL,
                adr REAL NOT NULL,
                hs_pct REAL NOT NULL,
                kr_ratio REAL NOT NULL,
                mvps INTEGER NOT NULL,
                elo_before INTEGER,
                elo_after INTEGER,
                elo_delta INTEGER,
                finished_at INTEGER NOT NULL,
                raw_scoreboard_json TEXT
            );

            CREATE INDEX IF NOT EXISTS idx_match_history_player_time
                ON match_history (player_id, finished_at DESC);

            CREATE TABLE IF NOT EXISTS match_participants (
                match_id TEXT NOT NULL,
                player_id TEXT NOT NULL,
                nickname TEXT NOT NULL,
                team_side TEXT NOT NULL,
                won_match INTEGER NOT NULL,
                finished_at INTEGER NOT NULL,
                PRIMARY KEY (match_id, player_id)
            );

            CREATE INDEX IF NOT EXISTS idx_participants_player
                ON match_participants (player_id, finished_at DESC);

            CREATE TABLE IF NOT EXISTS player_notes (
                target_key TEXT PRIMARY KEY,
                target_player_id TEXT,
                target_nickname TEXT NOT NULL,
                tag TEXT NOT NULL DEFAULT 'note',
                note_text TEXT NOT NULL,
                updated_at INTEGER NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_notes_nick_lower
                ON player_notes (LOWER(target_nickname));
            """
        )
        now = int(time.time())
        await self.conn.execute(
            """
            INSERT OR IGNORE INTO owner_profile (id, updated_at)
            VALUES (1, ?)
            """,
            (now,),
        )
        # Lightweight forward migrations for existing local SQLite databases
        async with self.conn.execute("PRAGMA table_info(owner_profile)") as cur:
            existing_cols = {row["name"] for row in await cur.fetchall()}
        if "peak_elo" not in existing_cols:
            await self.conn.execute("ALTER TABLE owner_profile ADD COLUMN peak_elo INTEGER")
        if "peak_elo_at" not in existing_cols:
            await self.conn.execute("ALTER TABLE owner_profile ADD COLUMN peak_elo_at INTEGER")
        await self.conn.commit()

    async def get_owner(self) -> OwnerProfile:
        async with self.conn.execute("SELECT * FROM owner_profile WHERE id = 1") as cur:
            row = await cur.fetchone()
        assert row is not None
        return OwnerProfile(
            telegram_id=row["telegram_id"],
            faceit_player_id=row["faceit_player_id"],
            faceit_nickname=row["faceit_nickname"],
            elo_goal=row["elo_goal"],
            peak_elo=row["peak_elo"],
            peak_elo_at=row["peak_elo_at"],
            last_known_elo=row["last_known_elo"],
            last_seen_match_id=row["last_seen_match_id"],
            notify_matches=bool(row["notify_matches"]),
            tilt_threshold=row["tilt_threshold"],
            session_gap_hours=row["session_gap_hours"],
        )

    async def set_telegram_owner(self, telegram_id: int) -> None:
        await self.conn.execute(
            "UPDATE owner_profile SET telegram_id = ?, updated_at = ? WHERE id = 1",
            (telegram_id, int(time.time())),
        )
        await self.conn.commit()

    async def set_faceit_account(
        self,
        player_id: str,
        nickname: str,
        current_elo: int | None,
        last_seen_match_id: str | None = None,
    ) -> None:
        now = int(time.time())
        owner = await self.get_owner()
        is_same_account = owner.faceit_player_id == player_id
        peak_elo = owner.peak_elo if is_same_account else None
        peak_elo_at = owner.peak_elo_at if is_same_account else None
        if current_elo is not None and (peak_elo is None or current_elo > peak_elo):
            peak_elo = current_elo
            peak_elo_at = now

        await self.conn.execute(
            """
            UPDATE owner_profile
            SET faceit_player_id = ?,
                faceit_nickname = ?,
                last_known_elo = ?,
                last_seen_match_id = ?,
                peak_elo = ?,
                peak_elo_at = ?,
                updated_at = ?
            WHERE id = 1
            """,
            (player_id, nickname, current_elo, last_seen_match_id, peak_elo, peak_elo_at, now),
        )
        await self.conn.commit()

    async def update_monitor_state(
        self,
        last_known_elo: int | None,
        last_seen_match_id: str | None,
    ) -> bool:
        """Update monitor state and return True if a new all-time peak ELO was reached."""
        now = int(time.time())
        owner = await self.get_owner()
        new_peak_reached = False
        peak_elo = owner.peak_elo
        peak_elo_at = owner.peak_elo_at

        if last_known_elo is not None and (peak_elo is None or last_known_elo > peak_elo):
            new_peak_reached = peak_elo is not None
            peak_elo = last_known_elo
            peak_elo_at = now

        await self.conn.execute(
            """
            UPDATE owner_profile
            SET last_known_elo = ?,
                last_seen_match_id = ?,
                peak_elo = ?,
                peak_elo_at = ?,
                updated_at = ?
            WHERE id = 1
            """,
            (last_known_elo, last_seen_match_id, peak_elo, peak_elo_at, now),
        )
        await self.conn.commit()
        return new_peak_reached

    async def set_peak_elo(self, peak_elo: int | None, peak_elo_at: int | None = None) -> None:
        now = int(time.time())
        await self.conn.execute(
            """
            UPDATE owner_profile
            SET peak_elo = ?,
                peak_elo_at = ?,
                updated_at = ?
            WHERE id = 1
            """,
            (peak_elo, peak_elo_at, now),
        )
        await self.conn.commit()

    async def set_elo_goal(self, elo_goal: int | None) -> None:
        await self.conn.execute(
            "UPDATE owner_profile SET elo_goal = ?, updated_at = ? WHERE id = 1",
            (elo_goal, int(time.time())),
        )
        await self.conn.commit()

    async def set_notify_matches(self, enabled: bool) -> None:
        await self.conn.execute(
            "UPDATE owner_profile SET notify_matches = ?, updated_at = ? WHERE id = 1",
            (1 if enabled else 0, int(time.time())),
        )
        await self.conn.commit()

    async def set_tilt_threshold(self, threshold: int) -> None:
        await self.conn.execute(
            "UPDATE owner_profile SET tilt_threshold = ?, updated_at = ? WHERE id = 1",
            (max(0, threshold), int(time.time())),
        )
        await self.conn.commit()

    async def has_match(self, match_id: str) -> bool:
        async with self.conn.execute(
            "SELECT 1 FROM match_history WHERE match_id = ?",
            (match_id,),
        ) as cur:
            return (await cur.fetchone()) is not None

    async def save_match(
        self,
        match: StoredMatch,
        participants: list[tuple[str, str, str]],
    ) -> None:
        """Persist a match and its participants (player_id, nickname, team_side)."""
        await self.conn.execute(
            """
            INSERT OR REPLACE INTO match_history (
                match_id, player_id, map_name, score, result,
                kills, deaths, assists, adr, hs_pct, kr_ratio, mvps,
                elo_before, elo_after, elo_delta, finished_at, raw_scoreboard_json
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                match.match_id,
                match.player_id,
                match.map_name,
                match.score,
                match.result,
                match.kills,
                match.deaths,
                match.assists,
                match.adr,
                match.hs_pct,
                match.kr_ratio,
                match.mvps,
                match.elo_before,
                match.elo_after,
                match.elo_delta,
                match.finished_at,
                match.raw_scoreboard_json,
            ),
        )
        for pid, nick, side in participants:
            if not pid:
                continue
            await self.conn.execute(
                """
                INSERT OR REPLACE INTO match_participants (
                    match_id, player_id, nickname, team_side, won_match, finished_at
                )
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (match.match_id, pid, nick, side, match.result, match.finished_at),
            )
        await self.conn.commit()

    async def get_recent_matches(self, player_id: str, limit: int = 30) -> list[StoredMatch]:
        async with self.conn.execute(
            """
            SELECT * FROM match_history
            WHERE player_id = ?
            ORDER BY finished_at DESC
            LIMIT ?
            """,
            (player_id, limit),
        ) as cur:
            rows = await cur.fetchall()
        return [self._row_to_match(row) for row in rows]

    async def get_match_by_id(self, match_id: str) -> StoredMatch | None:
        async with self.conn.execute(
            "SELECT * FROM match_history WHERE match_id = ?",
            (match_id,),
        ) as cur:
            row = await cur.fetchone()
        return self._row_to_match(row) if row is not None else None

    async def get_match_scoreboard(self, match_id: str) -> dict[str, Any] | None:
        match = await self.get_match_by_id(match_id)
        if not match or not match.raw_scoreboard_json:
            return None
        return json.loads(match.raw_scoreboard_json)

    async def get_match_participants(self, match_id: str) -> list[dict[str, str]]:
        async with self.conn.execute(
            """
            SELECT player_id, nickname, team_side
            FROM match_participants
            WHERE match_id = ?
            ORDER BY team_side ASC, nickname COLLATE NOCASE ASC
            """,
            (match_id,),
        ) as cur:
            rows = await cur.fetchall()
        return [
            {
                "player_id": r["player_id"],
                "nickname": r["nickname"],
                "team_side": r["team_side"],
            }
            for r in rows
        ]

    async def get_encounters_for_players(
        self,
        owner_player_id: str | None,
        player_ids: list[str],
    ) -> dict[str, EncounterSummary]:
        clean_ids = [pid for pid in player_ids if pid and pid != owner_player_id]
        if not clean_ids:
            return {}
        placeholders = ",".join("?" for _ in clean_ids)
        query = f"""
            SELECT
                player_id,
                COUNT(*) AS total,
                SUM(CASE WHEN team_side = 'ally' THEN 1 ELSE 0 END) AS with_me,
                SUM(CASE WHEN team_side = 'enemy' THEN 1 ELSE 0 END) AS against_me,
                SUM(CASE WHEN team_side = 'ally' AND won_match = 1 THEN 1 ELSE 0 END) AS wins_with_me,
                SUM(CASE WHEN team_side = 'enemy' AND won_match = 1 THEN 1 ELSE 0 END) AS wins_against_me,
                MAX(finished_at) AS last_seen_at
            FROM match_participants
            WHERE player_id IN ({placeholders})
            GROUP BY player_id
        """
        async with self.conn.execute(query, tuple(clean_ids)) as cur:
            rows = await cur.fetchall()
        return {
            row["player_id"]: EncounterSummary(
                player_id=row["player_id"],
                total=row["total"],
                with_me=row["with_me"] or 0,
                against_me=row["against_me"] or 0,
                wins_with_me=row["wins_with_me"] or 0,
                wins_against_me=row["wins_against_me"] or 0,
                last_seen_at=row["last_seen_at"] or 0,
            )
            for row in rows
        }

    async def upsert_note(
        self,
        nickname: str,
        note_text: str,
        tag: str = "note",
        player_id: str | None = None,
    ) -> PlayerNote:
        now = int(time.time())
        clean_nick = nickname.strip()
        target_key = player_id if player_id else f"nick:{clean_nick.lower()}"

        # If a nickname-only note existed previously and we now know player_id, upgrade it cleanly.
        if player_id:
            await self.conn.execute(
                "DELETE FROM player_notes WHERE target_key = ?",
                (f"nick:{clean_nick.lower()}",),
            )

        await self.conn.execute(
            """
            INSERT OR REPLACE INTO player_notes (
                target_key, target_player_id, target_nickname, tag, note_text, updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (target_key, player_id, clean_nick, tag, note_text.strip(), now),
        )
        await self.conn.commit()
        return PlayerNote(
            target_key=target_key,
            target_player_id=player_id,
            target_nickname=clean_nick,
            tag=tag,
            note_text=note_text.strip(),
            updated_at=now,
        )

    async def delete_note(self, nickname_or_key: str) -> bool:
        cleaned = nickname_or_key.strip()
        async with self.conn.execute(
            """
            DELETE FROM player_notes
            WHERE target_key = ? OR LOWER(target_nickname) = LOWER(?)
            """,
            (cleaned, cleaned),
        ) as cur:
            deleted = cur.rowcount > 0
        await self.conn.commit()
        return deleted

    async def list_notes(self, limit: int = 50) -> list[PlayerNote]:
        async with self.conn.execute(
            """
            SELECT * FROM player_notes
            ORDER BY updated_at DESC
            LIMIT ?
            """,
            (limit,),
        ) as cur:
            rows = await cur.fetchall()
        return [self._row_to_note(r) for r in rows]

    async def get_notes_for_players(
        self,
        player_ids: list[str],
        nicknames: list[str],
    ) -> dict[str, PlayerNote]:
        """Return notes indexed by player_id (when known) and lowercased nickname."""
        clauses: list[str] = []
        params: list[Any] = []
        clean_ids = [pid for pid in player_ids if pid]
        clean_nicks = [nick.strip().lower() for nick in nicknames if nick.strip()]

        if clean_ids:
            ph = ",".join("?" for _ in clean_ids)
            clauses.append(f"target_player_id IN ({ph})")
            params.extend(clean_ids)
        if clean_nicks:
            ph = ",".join("?" for _ in clean_nicks)
            clauses.append(f"LOWER(target_nickname) IN ({ph})")
            params.extend(clean_nicks)

        if not clauses:
            return {}

        sql = f"SELECT * FROM player_notes WHERE {' OR '.join(clauses)}"
        async with self.conn.execute(sql, tuple(params)) as cur:
            rows = await cur.fetchall()

        result: dict[str, PlayerNote] = {}
        for row in rows:
            note = self._row_to_note(row)
            if note.target_player_id:
                result[note.target_player_id] = note
            result[note.target_nickname.lower()] = note
        return result

    @staticmethod
    def _row_to_match(row: aiosqlite.Row) -> StoredMatch:
        return StoredMatch(
            match_id=row["match_id"],
            player_id=row["player_id"],
            map_name=row["map_name"],
            score=row["score"],
            result=row["result"],
            kills=row["kills"],
            deaths=row["deaths"],
            assists=row["assists"],
            adr=row["adr"],
            hs_pct=row["hs_pct"],
            kr_ratio=row["kr_ratio"],
            mvps=row["mvps"],
            elo_before=row["elo_before"],
            elo_after=row["elo_after"],
            elo_delta=row["elo_delta"],
            finished_at=row["finished_at"],
            raw_scoreboard_json=row["raw_scoreboard_json"],
        )

    @staticmethod
    def _row_to_note(row: aiosqlite.Row) -> PlayerNote:
        return PlayerNote(
            target_key=row["target_key"],
            target_player_id=row["target_player_id"],
            target_nickname=row["target_nickname"],
            tag=row["tag"],
            note_text=row["note_text"],
            updated_at=row["updated_at"],
        )
