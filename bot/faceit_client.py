"""Async client for FACEIT Data API v4 with TTL caching and rate-limit retries."""

from __future__ import annotations

import asyncio
import time
from typing import Any

import httpx


class FaceitApiError(Exception):
    """Base exception for FACEIT Data API failures."""

    def __init__(self, status_code: int, message: str) -> None:
        self.status_code = status_code
        self.message = message
        super().__init__(f"FACEIT API {status_code}: {message}")


class FaceitNotFoundError(FaceitApiError):
    """Resource not found (404)."""


class FaceitAuthError(FaceitApiError):
    """Invalid or unauthorized FACEIT API key (401/403)."""


class FaceitRateLimitError(FaceitApiError):
    """Rate limit exceeded even after retries (429)."""


class FaceitClient:
    """Async wrapper over https://open.faceit.com/data/v4."""

    BASE_URL = "https://open.faceit.com/data/v4"

    def __init__(
        self,
        api_key: str,
        *,
        max_concurrency: int = 8,
        default_ttl_seconds: int = 120,
    ) -> None:
        self._client = httpx.AsyncClient(
            base_url=self.BASE_URL,
            headers={
                "Authorization": f"Bearer {api_key}",
                "Accept": "application/json",
            },
            timeout=httpx.Timeout(15.0, connect=5.0),
        )
        self._semaphore = asyncio.Semaphore(max_concurrency)
        self._default_ttl = default_ttl_seconds
        self._cache: dict[str, tuple[float, Any]] = {}

    async def close(self) -> None:
        await self._client.aclose()

    def clear_cache(self) -> None:
        self._cache.clear()

    async def _request(
        self,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        use_cache: bool = True,
        ttl_seconds: int | None = None,
    ) -> dict[str, Any]:
        cache_key = self._make_cache_key(path, params)
        now = time.monotonic()

        if use_cache and cache_key in self._cache:
            expires_at, cached_payload = self._cache[cache_key]
            if now < expires_at:
                return cached_payload
            del self._cache[cache_key]

        ttl = ttl_seconds if ttl_seconds is not None else self._default_ttl
        payload = await self._fetch_with_retry(path, params)

        if use_cache and ttl > 0:
            self._cache[cache_key] = (time.monotonic() + ttl, payload)
        return payload

    async def _fetch_with_retry(
        self,
        path: str,
        params: dict[str, Any] | None,
    ) -> dict[str, Any]:
        max_attempts = 4
        for attempt in range(max_attempts):
            async with self._semaphore:
                response = await self._client.get(path, params=params)

            if response.status_code == 200:
                return response.json()

            if response.status_code in (401, 403):
                raise FaceitAuthError(
                    response.status_code,
                    "Неверный или отозванный FACEIT API key.",
                )

            if response.status_code == 404:
                raise FaceitNotFoundError(404, "Ресурс не найден на FACEIT.")

            if response.status_code == 429 or response.status_code >= 500:
                if attempt < max_attempts - 1:
                    retry_after = response.headers.get("Retry-After")
                    delay = (
                        float(retry_after)
                        if retry_after and retry_after.replace(".", "", 1).isdigit()
                        else 0.8 * (2**attempt)
                    )
                    await asyncio.sleep(min(delay, 6.0))
                    continue
                if response.status_code == 429:
                    raise FaceitRateLimitError(
                        429,
                        "FACEIT API временно ограничил частоту запросов.",
                    )

            raise FaceitApiError(
                response.status_code,
                response.text[:300] or "Неизвестная ошибка FACEIT API.",
            )

        raise FaceitApiError(500, "Не удалось получить ответ от FACEIT API.")

    @staticmethod
    def _make_cache_key(path: str, params: dict[str, Any] | None) -> str:
        if not params:
            return path
        sorted_items = "&".join(f"{k}={params[k]}" for k in sorted(params))
        return f"{path}?{sorted_items}"

    async def get_player_by_nickname(
        self,
        nickname: str,
        *,
        use_cache: bool = True,
    ) -> dict[str, Any]:
        return await self._request(
            "/players",
            params={"nickname": nickname.strip(), "game": "cs2"},
            use_cache=use_cache,
        )

    async def get_player_by_id(
        self,
        player_id: str,
        *,
        use_cache: bool = True,
    ) -> dict[str, Any]:
        return await self._request(
            f"/players/{player_id}",
            use_cache=use_cache,
        )

    async def get_player_stats_game(
        self,
        player_id: str,
        game: str = "cs2",
        *,
        use_cache: bool = True,
    ) -> dict[str, Any] | None:
        try:
            return await self._request(
                f"/players/{player_id}/stats/{game}",
                use_cache=use_cache,
            )
        except FaceitNotFoundError:
            return None

    async def get_player_stats_cs2(
        self,
        player_id: str,
        *,
        use_cache: bool = True,
    ) -> dict[str, Any] | None:
        return await self.get_player_stats_game(player_id, "cs2", use_cache=use_cache)

    async def get_player_recent_cs2_stats(
        self,
        player_id: str,
        *,
        limit: int = 20,
        use_cache: bool = True,
    ) -> list[dict[str, Any]]:
        try:
            payload = await self._request(
                f"/players/{player_id}/games/cs2/stats",
                params={"limit": limit},
                use_cache=use_cache,
            )
            return payload.get("items", [])
        except FaceitNotFoundError:
            return []

    async def get_player_history(
        self,
        player_id: str,
        *,
        limit: int = 20,
        use_cache: bool = False,
    ) -> list[dict[str, Any]]:
        try:
            payload = await self._request(
                f"/players/{player_id}/history",
                params={"game": "cs2", "limit": limit},
                use_cache=use_cache,
                ttl_seconds=15,
            )
            return payload.get("items", [])
        except FaceitNotFoundError:
            return []

    async def get_match(
        self,
        match_id: str,
        *,
        use_cache: bool = True,
    ) -> dict[str, Any]:
        return await self._request(
            f"/matches/{match_id}",
            use_cache=use_cache,
            ttl_seconds=25,
        )

    async def get_match_stats(
        self,
        match_id: str,
        *,
        use_cache: bool = True,
    ) -> dict[str, Any] | None:
        try:
            return await self._request(
                f"/matches/{match_id}/stats",
                use_cache=use_cache,
                ttl_seconds=60,
            )
        except FaceitNotFoundError:
            return None
