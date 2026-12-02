"""Request-level batching helpers for Serper cache reads and daily budget reservation."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Awaitable, Callable

from src.core.models import SearchParams
from src.discovery.search_canonicalizer import build_serper_cache_key


def build_serper_page_payload(
    query_str: str,
    page: int,
    params: SearchParams,
) -> dict:
    """Build the Serper Google search JSON payload for one ATS platform page."""
    payload: dict = {
        "q": query_str,
        "page": page,
        "num": 10,
        "hl": "en",
        "tbs": f"qdr:d{params.days_back}" if params.days_back and params.days_back > 0 else "qdr:d7",
    }
    if params.country_code:
        payload["gl"] = params.country_code.strip().lower()
    return payload


@dataclass
class SerperRequestBatch:
    """Holds one request's pre-fetched page-1 Serper cache hits and atomic budget pool."""

    page1_checked_platforms: set[str]
    page1_cache: dict[str, dict]
    reserved_remaining: int = 0
    prepared_budget: bool = False
    exhausted_on_prepare: bool = False
    day_utc: str = ""
    last_budget_count: int = 0
    _lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    _released: bool = False

    def was_page1_checked(self, platform: str, page: int) -> bool:
        """Return True if page 1 for ``platform`` was already covered by the batch cache read."""
        return page == 1 and platform in self.page1_checked_platforms

    def get_page1_cached(self, platform: str, page: int) -> dict | None:
        """Return the pre-fetched page-1 cached Serper response if available."""
        if page != 1:
            return None
        return self.page1_cache.get(platform)

    async def try_claim_slot(
        self,
        page: int,
        reserve_fallback: Callable[[], Awaitable[tuple[bool, int]]],
    ) -> tuple[bool, int]:
        """Claim one daily budget slot from the pre-reserved pool or single-slot fallback."""
        async with self._lock:
            if self.reserved_remaining > 0:
                self.reserved_remaining -= 1
                return (True, self.last_budget_count)
            if (page == 1 and self.prepared_budget) or self.exhausted_on_prepare:
                return (False, self.last_budget_count)
        return await reserve_fallback()

    async def release_unused_async(
        self,
        release_fn: Callable[[int, str], Awaitable[int]],
    ) -> int:
        """Refund any reserved Serper slots that were never used by tasks in this request."""
        async with self._lock:
            if self._released or self.reserved_remaining <= 0 or not self.day_utc:
                self._released = True
                return 0
            to_release = self.reserved_remaining
            self.reserved_remaining = 0
            self._released = True
        await release_fn(to_release, self.day_utc)
        return to_release


async def release_serper_batches_async(
    batches: list[SerperRequestBatch],
    release_fn: Callable[[int, str], Awaitable[int]],
) -> None:
    """Best-effort refund of unused reserved budget slots across request batches."""
    for batch in batches:
        await batch.release_unused_async(release_fn)


async def prepare_serper_request_batch(
    *,
    ats_queries: dict[str, str],
    params: SearchParams,
    cache_store: object,
    call_offload: Callable[..., Awaitable],
    has_api_key: bool,
    is_cache_only: bool,
    max_per_search: int,
    current_serper_calls: int,
    daily_budget: int,
) -> SerperRequestBatch:
    """Perform one batch Serper cache read and one atomic daily budget reservation."""
    if not ats_queries:
        return SerperRequestBatch(page1_checked_platforms=set(), page1_cache={})

    platform_keys: list[tuple[str, str]] = []
    for platform, query_str in ats_queries.items():
        payload = build_serper_page_payload(query_str, 1, params)
        platform_keys.append((platform, build_serper_cache_key(payload)))

    key_hits: dict[str, dict] = await call_offload(
        cache_store,
        cache_store.get_serper_cache_batch,  # type: ignore[attr-defined]
        [key for _, key in platform_keys],
    )
    page1_cache = {
        platform: key_hits[key]
        for platform, key in platform_keys
        if key in key_hits
    }
    checked_platforms = set(ats_queries.keys())
    missed_count = len(ats_queries) - len(page1_cache)
    remaining_per_search = max(0, max_per_search - current_serper_calls)

    if missed_count <= 0 or not has_api_key or is_cache_only or remaining_per_search <= 0:
        return SerperRequestBatch(
            page1_checked_platforms=checked_platforms,
            page1_cache=page1_cache,
            reserved_remaining=0,
            prepared_budget=False,
            exhausted_on_prepare=False,
        )

    to_reserve = min(missed_count, remaining_per_search)
    day_utc = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    granted, new_count = await call_offload(
        cache_store,
        cache_store.reserve_daily_budget,  # type: ignore[attr-defined]
        to_reserve,
        daily_budget,
        day_utc,
    )
    return SerperRequestBatch(
        page1_checked_platforms=checked_platforms,
        page1_cache=page1_cache,
        reserved_remaining=int(granted),
        prepared_budget=True,
        exhausted_on_prepare=int(granted) < to_reserve,
        day_utc=day_utc,
        last_budget_count=int(new_count),
    )
