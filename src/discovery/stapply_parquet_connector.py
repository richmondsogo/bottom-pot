"""Stapply CC0 1.0 public per-ATS Parquet shard connector -> in-RAM filter & dedupe -> Bulk Lane.

Reads Stapply's migrated v1 manifest (``https://storage.stapply.ai/jobs/v1/manifest.json``),
fetches targeted per-ATS Parquet shards (e.g. ``pinpoint``, ``lever``, ``ashby``) instead of
the multi-gigabyte ``all.parquet``, projects only needed columns (dropping ``raw``), filters to
fresh remote or Africa-located roles, caps per company, deduplicates by canonical apply URL and
SHA-256 content hash, and emits Bulk Lane batches.
"""

from __future__ import annotations

import hashlib
import io
import json
import math
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

import httpx
from loguru import logger
from pydantic import ValidationError

from src.core.exceptions import ResponseTooLargeError
from src.core.models import JobListing, JobSalary
from src.discovery.universal_connectors import build_job_eligibility
from src.extraction.category_classifier import classify_job_category_and_seniority
from src.extraction.domain_extractor import extract_registrable_domain
from src.extraction.field_normalizer import is_junk_or_roundup_title
from src.extraction.llm_eligibility import canonical_apply_url, content_hash_for_job
from src.extraction.salary_parser import normalize_currency_code, parse_text_salary
from src.extraction.work_model import resolve_work_model
from src.safety.url_safety import (
    UnsafeRedirectError,
    create_ssrf_safe_async_client,
    fetch_public_https_bytes,
    safe_http_url,
)
from src.storage.eligibility_state_machine import build_bulk_lane_batches
from src.storage.registry_schema import clean_description_for_storage

DEFAULT_STAPPLY_MANIFEST_URL = "https://storage.stapply.ai/jobs/v1/manifest.json"
DEFAULT_STAPPLY_PARQUET_URL = "https://storage.stapply.ai/jobs/v1/pinpoint/jobs.parquet"
DEFAULT_STAPPLY_ATS_SHARDS: tuple[str, ...] = ("pinpoint", "lever", "ashby")
MAX_STAPPLY_PARQUET_BYTES = 110 * 1024 * 1024  # 110 MiB hard ceiling per ATS shard

_STAPPLY_PARQUET_COLUMNS: tuple[str, ...] = (
    "url",
    "apply_url",
    "title",
    "company",
    "ats_type",
    "location",
    "country_iso",
    "region",
    "is_remote",
    "workplace_type",
    "salary_min",
    "salary_max",
    "salary_currency",
    "salary_period",
    "salary_summary",
    "employment_type",
    "department",
    "description",
    "posted_at",
    "company_website",
    "is_stale",
)

_AFRICA_COUNTRY_CODES: frozenset[str] = frozenset({
    "NG", "KE", "GH", "ZA", "EG", "RW", "UG", "TZ", "SN",
    "CI", "CM", "ET", "MA", "TN", "MU", "BW", "NA", "ZM", "ZW",
})

_AFRICA_LOCATION_RE = re.compile(
    r"\b(?:nigeria|lagos|abuja|port\s+harcourt|ibadan|kenya|nairobi|ghana|accra|"
    r"south\s+africa|cape\s+town|johannesburg|egypt|cairo|rwanda|kigali|"
    r"uganda|kampala|tanzania|senegal|dakar|morocco|tunisia|africa|emea)\b",
    re.IGNORECASE,
)

_ATS_TYPE_MAP: dict[str, str] = {
    "pinpoint": "pinpointhq",
    "pinpointhq": "pinpointhq",
    "ashby": "ashby",
    "lever": "lever",
    "greenhouse": "greenhouse",
    "recruitee": "recruitee",
    "workable": "workable",
    "teamtailor": "teamtailor",
    "personio": "personio",
    "smartrecruiters": "smartrecruiters",
    "workday": "workday",
}

_PERIOD_NORM: dict[str, str] = {
    "year": "year",
    "yearly": "year",
    "annual": "year",
    "annually": "year",
    "month": "month",
    "monthly": "month",
    "week": "week",
    "weekly": "week",
    "day": "day",
    "daily": "day",
    "hour": "hour",
    "hourly": "hour",
}


@dataclass(frozen=True)
class StapplyCohortConfig:
    manifest_url: str = DEFAULT_STAPPLY_MANIFEST_URL
    parquet_url: str | None = None
    ats_shards: tuple[str, ...] = DEFAULT_STAPPLY_ATS_SHARDS
    max_age_days: int = 14
    max_jobs_per_run: int = 200
    max_per_company: int = 4
    remote_only: bool = False
    remote_or_africa_only: bool = True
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
    shards_loaded: list[str] = field(default_factory=list)
    shards_skipped: list[str] = field(default_factory=list)


def _parse_bool(raw: Any) -> bool:
    if isinstance(raw, bool):
        return raw
    if isinstance(raw, str):
        low = raw.strip().lower()
        if low in ("true", "1", "yes"):
            return True
        if low in ("false", "0", "no", ""):
            return False
        return False
    if isinstance(raw, (int, float)):
        return math.isfinite(float(raw)) and float(raw) != 0.0
    return False


def _parse_ts(raw: Any) -> datetime | None:
    if isinstance(raw, bool):
        return None
    if isinstance(raw, datetime):
        return raw if raw.tzinfo else raw.replace(tzinfo=timezone.utc)
    if isinstance(raw, (int, float)):
        val = float(raw)
        if not math.isfinite(val) or val <= 0:
            return None
        if val > 1e11:
            val /= 1000.0
        try:
            return datetime.fromtimestamp(val, tz=timezone.utc)
        except (OSError, OverflowError, ValueError):
            return None
    if isinstance(raw, str) and raw.strip():
        try:
            dt = datetime.fromisoformat(raw.strip().replace("Z", "+00:00"))
            return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
        except ValueError:
            return None
    return None


def _normalize_work_model(raw_wm: Any, *, is_remote: bool) -> str | None:
    low = str(raw_wm or "").strip().lower().replace("-", "_").replace(" ", "_")
    if low in ("remote", "fully_remote", "anywhere"):
        return "remote"
    if low == "hybrid":
        return "hybrid"
    if low in ("onsite", "on_site", "in_person", "office"):
        return "in_person"
    return "remote" if is_remote else None


def _coerce_salary_int(raw: Any) -> int | None:
    if raw is None or raw == "" or isinstance(raw, bool):
        return None
    try:
        val = float(raw)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(val) or val <= 0:
        return None
    return int(round(val))


def _parse_stapply_salary(row: dict[str, Any]) -> JobSalary | str | None:
    min_i = _coerce_salary_int(row.get("salary_min"))
    max_i = _coerce_salary_int(row.get("salary_max"))
    if min_i is not None and max_i is not None and min_i > max_i:
        min_i, max_i = max_i, min_i
    cur = normalize_currency_code(str(row.get("salary_currency") or ""))
    per_raw = str(row.get("salary_period") or "").strip().lower()
    per = _PERIOD_NORM.get(per_raw) if per_raw else None
    if cur and (min_i is not None or max_i is not None):
        try:
            return JobSalary(
                minimum=min_i,
                maximum=max_i,
                currency=cur,
                period=per,
                source="stapply_structured",
            )
        except ValueError:
            pass
    summary = str(row.get("salary_summary") or row.get("salary") or "").strip()
    if summary:
        parsed = parse_text_salary(summary)
        if parsed is not None:
            return parsed
        return summary
    return None


def iter_parquet_rows(source: bytes | Path | str) -> list[dict[str, Any]]:
    """Read rows from Parquet bytes/file (projecting slim columns via pyarrow) or JSONL fallback."""
    if isinstance(source, (str, Path)):
        raw_bytes = Path(source).read_bytes()
    else:
        raw_bytes = source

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

    try:
        import pyarrow.parquet as pq  # type: ignore[import-not-found]
    except ImportError as exc:
        raise RuntimeError(
            "Reading binary .parquet files requires pyarrow (`pip install pyarrow`)."
        ) from exc
    buf = io.BytesIO(raw_bytes)
    pf = pq.ParquetFile(buf)
    available = set(pf.schema_arrow.names)
    selected = [col for col in _STAPPLY_PARQUET_COLUMNS if col in available]
    buf.seek(0)
    table = pq.read_table(buf, columns=selected if selected else None)
    return table.to_pylist()


def filter_and_plan_stapply_cohort(
    rows: Iterable[dict[str, Any]],
    *,
    config: StapplyCohortConfig,
    existing_canonical_urls: set[str] | None = None,
    existing_content_hashes: set[str] | None = None,
    now: float | None = None,
    max_jobs_override: int | None = None,
    per_company_counts: dict[str, int] | None = None,
) -> StapplyIngestPlan:
    """Filter Stapply rows in RAM, deduplicate, and build Bulk Lane batches."""
    plan = StapplyIngestPlan()
    cap = config.max_jobs_per_run if max_jobs_override is None else max(0, int(max_jobs_override))
    if cap <= 0:
        return plan

    now_ts = datetime.now(timezone.utc).timestamp() if now is None else float(now)
    cutoff_ts = now_ts - max(1, config.max_age_days) * 86400.0

    seen_urls = {canonical_apply_url(u) for u in (existing_canonical_urls or set()) if u}
    seen_hashes = set(existing_content_hashes or set())
    per_company = per_company_counts if per_company_counts is not None else {}
    target_countries = {c.strip().lower() for c in config.target_countries if c.strip()}
    target_keywords = tuple(k.strip().lower() for k in config.target_keywords if k.strip())

    batch_pairs: list[tuple[str, str]] = []

    for row in rows:
        if not isinstance(row, dict):
            continue
        plan.total_scanned += 1
        if _parse_bool(row.get("is_stale")):
            plan.filtered_out += 1
            continue

        title = str(row.get("title") or row.get("job_title") or "").strip()
        company = str(row.get("company") or row.get("company_name") or "").strip()
        url = safe_http_url(str(row.get("apply_url") or row.get("url") or ""))
        if not title or not company or not url or is_junk_or_roundup_title(title):
            plan.filtered_out += 1
            continue

        raw_ats = str(
            row.get("ats_type") or row.get("ats_provider") or row.get("provider") or "stapply"
        ).strip().lower()
        prov = _ATS_TYPE_MAP.get(raw_ats, raw_ats or "stapply")

        raw_desc = str(row.get("description") or "").strip()
        desc = clean_description_for_storage(raw_desc, provider=prov) or ""
        if len(desc) < 120:
            plan.filtered_out += 1
            continue

        posted_dt = _parse_ts(row.get("posted_at") or row.get("date_posted") or row.get("created_at"))
        if posted_dt and posted_dt.timestamp() < cutoff_ts:
            plan.filtered_out += 1
            continue

        location = str(row.get("location") or "").strip() or None
        country_iso = str(row.get("country_iso") or row.get("country") or "").strip().upper()
        raw_wp = row.get("workplace_type") or row.get("work_model")
        loc_low = (location or "").lower()
        is_remote = (
            _parse_bool(row.get("is_remote"))
            or str(raw_wp or "").strip().lower() in ("remote", "fully_remote", "anywhere")
            or ("remote" in loc_low)
        )
        work_model = _normalize_work_model(raw_wp, is_remote=is_remote)

        if config.remote_only and not is_remote:
            plan.filtered_out += 1
            continue

        if target_countries:
            country_low = country_iso.lower()
            if country_low not in target_countries and not any(tc in loc_low for tc in target_countries):
                plan.filtered_out += 1
                continue
        elif config.remote_or_africa_only:
            in_africa = (country_iso in _AFRICA_COUNTRY_CODES) or bool(_AFRICA_LOCATION_RE.search(loc_low))
            if not is_remote and not in_africa:
                plan.filtered_out += 1
                continue

        if target_keywords:
            hay = f"{title} {desc[:400]}".lower()
            if not any(kw in hay for kw in target_keywords):
                plan.filtered_out += 1
                continue

        comp_key = company.lower()
        if config.max_per_company > 0 and per_company.get(comp_key, 0) >= config.max_per_company:
            plan.filtered_out += 1
            continue

        canon_url = canonical_apply_url(url)
        if canon_url in seen_urls:
            plan.deduped_existing += 1
            continue

        raw_domain = str(row.get("company_domain") or row.get("company_website") or "").strip()
        company_domain = extract_registrable_domain(raw_domain) if raw_domain else None
        department = str(row.get("department") or "").strip() or None
        employment_type = str(row.get("employment_type") or "").strip() or None
        wm_source: str | None = "api:stapply" if work_model else None
        wm_evidence: str | None = None
        if not work_model:
            wm_res = resolve_work_model(title=title, location=location, description=desc)
            if wm_res.value:
                work_model = wm_res.value
                wm_source = wm_res.source
                wm_evidence = wm_res.evidence

        cat, sen = classify_job_category_and_seniority(
            title, department=department, employment_type=employment_type
        )

        jid_hash = hashlib.sha256(f"stapply:{canon_url}".encode("utf-8")).hexdigest()[:16]
        try:
            job = JobListing(
                id=f"stapply:{jid_hash}",
                title=title,
                company=company,
                company_domain=company_domain,
                location=location,
                is_remote=is_remote,
                work_model=work_model,
                work_model_source=wm_source,
                work_model_evidence=wm_evidence,
                work_model_inferred=(wm_source == "location_inferred"),
                employment_type=employment_type,
                department=department,
                category=cat,
                seniority=sen,
                salary=_parse_stapply_salary(row),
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
        except ValidationError as exc:
            logger.debug(f"[stapply] skipping invalid row ({title[:40]}): {exc.error_count()} errors")
            plan.filtered_out += 1
            continue
        chash = content_hash_for_job(job)
        if chash in seen_hashes:
            plan.deduped_existing += 1
            continue

        job.eligibility = build_job_eligibility(job)
        seen_urls.add(canon_url)
        seen_hashes.add(chash)
        per_company[comp_key] = per_company.get(comp_key, 0) + 1
        plan.net_new_jobs.append(job)
        batch_pairs.append((job.id, chash))

        if len(plan.net_new_jobs) >= cap:
            break

    plan.bulk_batches = build_bulk_lane_batches(
        batch_pairs,
        max_batch_size=max(250, min(500, int(config.bulk_batch_size))),
    )
    return plan


class StapplyParquetConnector:
    """Downloads Stapply v1 per-ATS Parquet shards via manifest.json and emits a Bulk Lane plan."""

    def __init__(
        self,
        config: StapplyCohortConfig | None = None,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.config = config or StapplyCohortConfig()
        self._transport = transport

    async def _resolve_shard_urls(self, client: httpx.AsyncClient) -> list[tuple[str, str]]:
        if self.config.parquet_url:
            return [("custom", self.config.parquet_url)]
        try:
            status, body, _, _ = await fetch_public_https_bytes(
                client,
                self.config.manifest_url,
                timeout=30.0,
                max_bytes=4 * 1024 * 1024,
            )
            if status >= 400 or not body:
                logger.warning(f"[stapply] manifest HTTP {status}")
                return []
            manifest = json.loads(body.decode("utf-8", errors="replace"))
        except (httpx.HTTPError, UnsafeRedirectError, ResponseTooLargeError, ValueError, OSError) as exc:
            logger.warning(f"[stapply] manifest error: {type(exc).__name__}")
            return []

        by_ats = manifest.get("by_ats") if isinstance(manifest, dict) else None
        if not isinstance(by_ats, dict):
            logger.warning("[stapply] manifest missing by_ats mapping")
            return []

        resolved: list[tuple[str, str]] = []
        for shard in self.config.ats_shards:
            entry = by_ats.get(shard)
            if not isinstance(entry, dict):
                logger.warning(f"[stapply] shard '{shard}' missing from manifest")
                continue
            size_b = int(entry.get("parquet_size_bytes") or 0)
            p_url = safe_http_url(str(entry.get("parquet") or ""))
            if not p_url:
                continue
            if size_b > MAX_STAPPLY_PARQUET_BYTES:
                logger.warning(
                    f"[stapply] skipping shard '{shard}': {round(size_b / 1048576, 1)} MB exceeds cap"
                )
                continue
            resolved.append((shard, p_url))
        return resolved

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
                "timeout": 90.0,
            }
            if self._transport is not None:
                kwargs["transport"] = self._transport
            client = create_ssrf_safe_async_client(**kwargs)
        try:
            shards = await self._resolve_shard_urls(client)
            if not shards:
                return StapplyIngestPlan()

            combined = StapplyIngestPlan()
            seen_urls = {canonical_apply_url(u) for u in (existing_canonical_urls or set()) if u}
            seen_hashes = set(existing_content_hashes or set())
            per_company: dict[str, int] = {}
            all_pairs: list[tuple[str, str]] = []

            for shard_name, shard_url in shards:
                remaining = self.config.max_jobs_per_run - len(combined.net_new_jobs)
                if remaining <= 0:
                    break
                try:
                    status, raw_bytes, _, _ = await fetch_public_https_bytes(
                        client,
                        shard_url,
                        timeout=90.0,
                        max_bytes=MAX_STAPPLY_PARQUET_BYTES,
                    )
                except (httpx.HTTPError, UnsafeRedirectError, ResponseTooLargeError, OSError) as exc:
                    logger.warning(f"[stapply:{shard_name}] download error: {type(exc).__name__}")
                    combined.shards_skipped.append(shard_name)
                    continue
                if status >= 400 or not raw_bytes:
                    logger.warning(f"[stapply:{shard_name}] download HTTP {status}")
                    combined.shards_skipped.append(shard_name)
                    continue
                try:
                    rows = iter_parquet_rows(raw_bytes)
                except (ValueError, OSError, RuntimeError) as exc:
                    logger.warning(f"[stapply:{shard_name}] parse error: {type(exc).__name__}: {exc}")
                    combined.shards_skipped.append(shard_name)
                    continue

                part = filter_and_plan_stapply_cohort(
                    rows,
                    config=self.config,
                    existing_canonical_urls=seen_urls,
                    existing_content_hashes=seen_hashes,
                    max_jobs_override=remaining,
                    per_company_counts=per_company,
                )
                combined.total_scanned += part.total_scanned
                combined.filtered_out += part.filtered_out
                combined.deduped_existing += part.deduped_existing
                combined.net_new_jobs.extend(part.net_new_jobs)
                combined.shards_loaded.append(shard_name)
                for j in part.net_new_jobs:
                    if j.apply_url:
                        seen_urls.add(canonical_apply_url(j.apply_url))
                    ch = content_hash_for_job(j)
                    seen_hashes.add(ch)
                    all_pairs.append((j.id, ch))

            combined.bulk_batches = build_bulk_lane_batches(
                all_pairs,
                max_batch_size=max(250, min(500, int(self.config.bulk_batch_size))),
            )
            return combined
        finally:
            if own_client:
                await client.aclose()
