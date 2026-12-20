"""Push Indexing clients: Google Indexing API (URL_UPDATED/URL_DELETED) + IndexNow.

Both clients degrade cleanly (zero external calls, ``skipped: "not_configured"``)
when credentials are unset, and support ``httpx.AsyncBaseTransport`` injection
for 100% offline testing.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

import httpx
from loguru import logger

from src.core.settings import settings

GOOGLE_INDEXING_ENDPOINT = "https://indexing.googleapis.com/v3/urlNotifications:publish"
INDEXNOW_ENDPOINT = "https://api.indexnow.org/indexnow"
INDEXNOW_MAX_URLS_PER_BATCH = 10_000

# Process-level UTC-day quota tracker so repeated notify_job_urls() calls share daily limit.
_GOOGLE_DAILY_QUOTA: dict[str, int] = {}


class GoogleIndexingClient:
    """Google Indexing API client for JobPosting URL_UPDATED and URL_DELETED notifications."""

    def __init__(
        self,
        *,
        access_token: str | None = None,
        daily_limit: int | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
        share_daily_quota: bool = False,
    ) -> None:
        self.access_token = (
            access_token if access_token is not None else settings.google_indexing_access_token
        ).strip()
        self.daily_limit = max(
            1,
            int(daily_limit if daily_limit is not None else settings.google_indexing_daily_limit),
        )
        self._transport = transport
        self._share_daily_quota = share_daily_quota
        self._quota_day: str = ""
        self._quota_used: int = 0

    def _remaining_quota(self) -> int:
        today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        if self._share_daily_quota:
            used = _GOOGLE_DAILY_QUOTA.get(today, 0)
            return max(0, self.daily_limit - used)
        if self._quota_day != today:
            self._quota_day = today
            self._quota_used = 0
        return max(0, self.daily_limit - self._quota_used)

    def _record_quota_use(self) -> None:
        today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        if self._share_daily_quota:
            _GOOGLE_DAILY_QUOTA[today] = _GOOGLE_DAILY_QUOTA.get(today, 0) + 1
        else:
            if self._quota_day != today:
                self._quota_day = today
                self._quota_used = 0
            self._quota_used += 1

    async def notify(
        self,
        urls: list[str],
        *,
        notification_type: str = "URL_UPDATED",
    ) -> dict[str, Any]:
        if notification_type not in {"URL_UPDATED", "URL_DELETED"}:
            raise ValueError(f"Unsupported Google Indexing notification type: {notification_type!r}")
        unique_urls = list(dict.fromkeys(u.strip() for u in urls if isinstance(u, str) and u.strip()))
        if not unique_urls:
            return {"submitted": 0, "failed": 0, "skipped_quota": 0, "skipped": None}
        if not self.access_token:
            return {
                "submitted": 0,
                "failed": 0,
                "skipped_quota": 0,
                "skipped": "not_configured",
            }

        submitted = 0
        failed = 0
        skipped_quota = 0
        client_kwargs: dict[str, Any] = {}
        if self._transport is not None:
            client_kwargs["transport"] = self._transport

        async with httpx.AsyncClient(**client_kwargs) as client:
            for url in unique_urls:
                if self._remaining_quota() <= 0:
                    skipped_quota += 1
                    continue
                try:
                    resp = await client.post(
                        GOOGLE_INDEXING_ENDPOINT,
                        headers={
                            "Authorization": f"Bearer {self.access_token}",
                            "Content-Type": "application/json",
                        },
                        json={"url": url, "type": notification_type},
                        timeout=15.0,
                    )
                    if resp.status_code < 300:
                        submitted += 1
                        self._record_quota_use()
                    else:
                        failed += 1
                        logger.warning(
                            f"[push-index:google] HTTP {resp.status_code} for {url}: {resp.text[:160]}"
                        )
                except httpx.HTTPError as exc:
                    failed += 1
                    logger.warning(f"[push-index:google] transport error: {type(exc).__name__}")

        return {
            "submitted": submitted,
            "failed": failed,
            "skipped_quota": skipped_quota,
            "skipped": None,
        }


class IndexNowClient:
    """IndexNow batch ping client (free, unlimited — feeds Bing & ChatGPT Search)."""

    def __init__(
        self,
        *,
        host: str | None = None,
        api_key: str | None = None,
        key_location: str | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.api_key = (api_key if api_key is not None else settings.indexnow_key).strip()
        self.host = (host or "").strip()
        self.key_location = (key_location or "").strip()
        self._transport = transport

    async def submit_urls(self, urls: list[str]) -> dict[str, Any]:
        unique_urls = list(dict.fromkeys(u.strip() for u in urls if isinstance(u, str) and u.strip()))
        if not unique_urls:
            return {"submitted": 0, "failed": 0, "skipped": None}
        if not self.api_key or not self.host:
            return {"submitted": 0, "failed": 0, "skipped": "not_configured"}

        key_loc = self.key_location or f"https://{self.host}/{self.api_key}.txt"
        submitted = 0
        failed = 0
        client_kwargs: dict[str, Any] = {}
        if self._transport is not None:
            client_kwargs["transport"] = self._transport

        async with httpx.AsyncClient(**client_kwargs) as client:
            for i in range(0, len(unique_urls), INDEXNOW_MAX_URLS_PER_BATCH):
                batch = unique_urls[i : i + INDEXNOW_MAX_URLS_PER_BATCH]
                try:
                    resp = await client.post(
                        INDEXNOW_ENDPOINT,
                        headers={"Content-Type": "application/json; charset=utf-8"},
                        json={
                            "host": self.host,
                            "key": self.api_key,
                            "keyLocation": key_loc,
                            "urlList": batch,
                        },
                        timeout=15.0,
                    )
                    if resp.status_code < 300:
                        submitted += len(batch)
                    else:
                        failed += len(batch)
                        logger.warning(
                            f"[push-index:indexnow] HTTP {resp.status_code}: {resp.text[:160]}"
                        )
                except httpx.HTTPError as exc:
                    failed += len(batch)
                    logger.warning(f"[push-index:indexnow] transport error: {type(exc).__name__}")

        return {"submitted": submitted, "failed": failed, "skipped": None}


class PushIndexingDispatcher:
    """Simultaneously pings Google Indexing API and IndexNow on job publish or expiry."""

    def __init__(
        self,
        *,
        google: GoogleIndexingClient | None = None,
        indexnow: IndexNowClient | None = None,
    ) -> None:
        self.google = google or GoogleIndexingClient()
        self.indexnow = indexnow or IndexNowClient()

    async def notify_published(self, urls: list[str]) -> dict[str, Any]:
        g_res = await self.google.notify(urls, notification_type="URL_UPDATED")
        i_res = await self.indexnow.submit_urls(urls)
        return {"google": g_res, "indexnow": i_res}

    async def notify_expired(self, urls: list[str]) -> dict[str, Any]:
        g_res = await self.google.notify(urls, notification_type="URL_DELETED")
        i_res = await self.indexnow.submit_urls(urls)
        return {"google": g_res, "indexnow": i_res}


async def notify_job_urls(
    urls: list[str],
    *,
    action: str = "URL_UPDATED",
    transport: httpx.AsyncBaseTransport | None = None,
) -> dict[str, Any]:
    """Convenience wrapper dispatching publish (``URL_UPDATED``) or expiry (``URL_DELETED``) pings."""
    import urllib.parse

    from src.api.crawler_seo import resolve_site_origin

    host = (urllib.parse.urlparse(resolve_site_origin()).hostname or "").strip()
    dispatcher = PushIndexingDispatcher(
        google=GoogleIndexingClient(transport=transport, share_daily_quota=True),
        indexnow=IndexNowClient(host=host, transport=transport),
    )
    if action == "URL_DELETED":
        return await dispatcher.notify_expired(urls)
    return await dispatcher.notify_published(urls)
