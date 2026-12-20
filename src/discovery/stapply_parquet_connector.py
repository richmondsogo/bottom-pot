"""Stapply ``all.parquet`` cohort connector -> in-RAM filter & dedupe -> Bulk Lane batches.

Designed to run inside GitHub Actions RAM (no Vercel timeout/memory limits):
- Reads Stapply ``all.parquet`` via ``pyarrow.parquet`` (when installed) or structured
  JSONL/iterable rows (for lightweight environments and offline unit tests).
- Filters fresh target cohorts (max age days, target countries/categories/remote).
- Deduplicates in-memory by ``canonical_apply_url`` and SHA-256 ``content_hash`` against
  existing DB rows before chunking net-new jobs into Bulk Lane batches (250-500 jobs).
"""

from __future__ import annotations

import hashlib
import io
import json
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

import httpx
from loguru import logger

from src.core.exceptions import ResponseTooLargeError
from src.core.models import JobListing
from src.discovery.universal_connectors import build_job_eligibility
from src.extraction.llm_eligibility import canonical_apply_url, content_hash_for_job
from src.safety.url_safety import (
    create_ssrf_safe_async_client,
    fetch_public_https_bytes,
    safe_http_url,
)
from src.storage.eligibility_state_machine import build_bulk_lane_batches

DEFAULT_STAPPLY_PARQUET_URL = "https://huggingface.co/datasets/stapply/jobs/resolve/main/all.parquet"
MAX_STAPPLY_PARQUET_BYTES = 64 * 1024 * 1024  # 64 MiB hard ceiling


@dataclass(frozen=True)
class StapplyCohortConfig:
    parquet_url: str = DEFAULT_STAPPLY_PARQUET_URL
    max_age_days: int = 14
    max_jobs_per_run: int = 1000
    remote_only: bool = False
    target_countries: tuple[str, ...] = ()
    target_keywords: tuple[str, ...] = ()
    bulk_batch_size: int = 300
    enabled: bool = True


@dataclass
class StapplyIngestPlan:
    total_scanned: int = 0
    filtered_out: int = 0
    deduped_existing: int = 0
    net_new_jobs: list[JobListing] = field(default_factory=list)
    bulk_batches: list[list[tuple[str, str]]] = field(default_factory=list)


def _parse_ts(raw: Any) -> datetime | None:
    if isinstance(raw, datetime):
        return raw if raw.tzinfo else raw.replace(tzinfo=timezone.utc)
    if isinstance(raw, (int, float)) and raw > 0:
        return datetime.fromtimestamp(float(raw), tz=timezone.utc)
    if isinstance(raw, str) and raw.strip():
        try:
            dt = datetime.fromisoformat(raw.strip().replace("Z", "+00:00"))
            return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
        except ValueError:
            return None
    return None


def iter_parquet_rows(source: bytes | Path | str) -> list[dict[str, Any]]:
    """Read rows from Parquet bytes/file (using pyarrow when installed) or JSONL fallback."""
    if isinstance(source, (str, Path)):
        p = Path(source)
        raw_bytes = p.read_bytes()
    else:
        raw_bytes = source

    # Detect JSONL/JSON text payload (used in lightweight runs & offline fixtures)
    stripped = raw_bytes.lstrip()
    if stripped.startswith((b"{", b"[")):
        text = raw_bytes.decode("utf-8", errors="replace")
        if stripped.startswith(b"["):
            data = json.loads(text)
            return [r for r in data if isinstance(r, dict)]
        out: list[dict[str, Any]] = []
        for line in text.splitlines():
            line = line.strip()
            if not line:
                continue
            item = json.loads(line)
            if isinstance(item, dict):
                out.append(item)
        return out

    # Parquet binary payload (PAR1 magic header)
    try:
        import pyarrow.parquet as pq  # type: ignore[import-not-found]
    except ImportError as exc:
        raise RuntimeError(
            "Reading binary .parquet files requires pyarrow (`pip install pyarrow`)."
        ) from exc
    table = pq.read_table(io.BytesIO(raw_bytes))
    return table.to_pylist()


def filter_and_plan_stapply_cohort(
    rows: Iterable[dict[str, Any]],
    *,
    config: StapplyCohortConfig,
    existing_canonical_urls: set[str] | None = None,
    existing_content_hashes: set[str] | None = None,
    now: float | None = None,
) -> StapplyIngestPlan:
    """Filter Stapply rows in RAM, deduplicate, and build Bulk Lane batches (250-500 jobs)."""
    plan = StapplyIngestPlan()
    now_ts = datetime.now(timezone.utc).timestamp() if now is None else float(now)
    cutoff_ts = now_ts - max(1, config.max_age_days) * 86400.0

    seen_urls = {canonical_apply_url(u) for u in (existing_canonical_urls or set()) if u}
    seen_hashes = set(existing_content_hashes or set())
    target_countries = {c.strip().lower() for c in config.target_countries if c.strip()}
    target_keywords = tuple(k.strip().lower() for k in config.target_keywords if k.strip())

    batch_pairs: list[tuple[str, str]] = []

    for row in rows:
        if not isinstance(row, dict):
            continue
        plan.total_scanned += 1
        title = str(row.get("title") or row.get("job_title") or "").strip()
        company = str(row.get("company") or row.get("company_name") or "").strip()
        url = safe_http_url(str(row.get("url") or row.get("apply_url") or ""))
        desc = str(row.get("description") or "").strip()
        location = str(row.get("location") or "").strip() or None
        work_model = str(row.get("work_model") or "").strip().lower() or None

        if not title or not company or not url or len(desc) < 120:
            plan.filtered_out += 1
            continue

        posted_dt = _parse_ts(row.get("posted_at") or row.get("date_posted") or row.get("created_at"))
        if posted_dt and posted_dt.timestamp() < cutoff_ts:
            plan.filtered_out += 1
            continue

        is_remote = bool(row.get("is_remote")) or (work_model == "remote") or bool(
            location and "remote" in location.lower()
        )
        if config.remote_only and not is_remote:
            plan.filtered_out += 1
            continue

        if target_countries:
            loc_low = (location or "").lower()
            country_val = str(row.get("country") or "").strip().lower()
            if country_val not in target_countries and not any(tc in loc_low for tc in target_countries):
                plan.filtered_out += 1
                continue

        if target_keywords:
            hay = f"{title} {desc[:400]}".lower()
            if not any(kw in hay for kw in target_keywords):
                plan.filtered_out += 1
                continue

        canon_url = canonical_apply_url(url)
        if canon_url in seen_urls:
            plan.deduped_existing += 1
            continue

        jid_hash = hashlib.sha256(f"stapply:{canon_url}".encode("utf-8")).hexdigest()[:16]
        prov = str(row.get("ats_provider") or row.get("provider") or "stapply").strip().lower()
        job = JobListing(
            id=f"stapply:{jid_hash}",
            title=title,
            company=company,
            company_domain=str(row.get("company_domain") or "").strip() or None,
            location=location,
            work_model="remote" if is_remote else work_model,
            employment_type=str(row.get("employment_type") or "").strip() or None,
            salary=str(row.get("salary") or "").strip() or None,
            description=desc,
            apply_url=url,
            source_url=url,
            query_used="stapply_cohort",
            ats_source=prov,
            posted_at=posted_dt.isoformat() if posted_dt else None,
            provider=prov,
            data_source="api",
            scraped_at=datetime.now(timezone.utc),
        )
        chash = content_hash_for_job(job)
        if chash in seen_hashes:
            plan.deduped_existing += 1
            continue

        job.eligibility = build_job_eligibility(job)
        seen_urls.add(canon_url)
        seen_hashes.add(chash)
        plan.net_new_jobs.append(job)
        batch_pairs.append((job.id, chash))

        if len(plan.net_new_jobs) >= config.max_jobs_per_run:
            break

    plan.bulk_batches = build_bulk_lane_batches(
        batch_pairs,
        max_batch_size=max(250, min(500, int(config.bulk_batch_size))),
    )
    return plan


class StapplyParquetConnector:
    """Downloads Stapply ``all.parquet`` and returns a deduplicated Bulk Lane ingest plan."""

    def __init__(
        self,
        config: StapplyCohortConfig | None = None,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.config = config or StapplyCohortConfig()
        self._transport = transport

    async def fetch_plan(
        self,
        *,
        existing_canonical_urls: set[str] | None = None,
        existing_content_hashes: set[str] | None = None,
        client: httpx.AsyncClient | None = None,
    ) -> StapplyIngestPlan:
        if not self.config.enabled:
            return StapplyIngestPlan()
        own_client = client is None
        if own_client:
            kwargs: dict[str, Any] = {
                "headers": {"User-Agent": "BottomPotBot/1.0"},
                "timeout": 60.0,
            }
            if self._transport is not None:
                kwargs["transport"] = self._transport
            client = create_ssrf_safe_async_client(**kwargs)
        try:
            try:
                status, raw_bytes, _, _ = await fetch_public_https_bytes(
                    client,
                    self.config.parquet_url,
                    timeout=60.0,
                    max_bytes=MAX_STAPPLY_PARQUET_BYTES,
                )
            except (httpx.HTTPError, ResponseTooLargeError) as exc:
                logger.warning(f"[stapply] download error: {type(exc).__name__}")
                return StapplyIngestPlan()
            if status >= 400:
                logger.warning(f"[stapply] download HTTP {status}")
                return StapplyIngestPlan()
            rows = iter_parquet_rows(raw_bytes)
            return filter_and_plan_stapply_cohort(
                rows,
                config=self.config,
                existing_canonical_urls=existing_canonical_urls,
                existing_content_hashes=existing_content_hashes,
            )
        finally:
            if own_client:
                await client.aclose()
