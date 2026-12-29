"""Zero-credit ATS board slug indexer ($0 Serper cost).

Discovers employer ATS slugs from three free public sources:
1. Common Crawl CDX Index API (latest crawl index, path-based & subdomain ATS engines)
2. Certificate Transparency logs (crt.sh) for subdomain-based ATS hosts
3. Existing database & feed apply URLs (SimplifyJobs, Stapply, Nigerian RSS links)

Every candidate slug is verified directly against its native public ATS API and
scored for tech/digital/remote/Africa relevance so empty boards and non-tech
mega-bloat (e.g. physical lab/inspection chains) are rejected before registration.
Bulk auto-discovery targets the 6 single-GET engines (greenhouse, lever, ashby,
recruitee, teamtailor, pinpointhq) and excludes SmartRecruiters (robots Disallow: /).
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import secrets
import time
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import quote, urlparse

import httpx
from loguru import logger

from src.ats.ats_url_parser import is_valid_board_slug, parse_ats_url
from src.core.exceptions import ResponseTooLargeError, SafetyError
from src.extraction.category_classifier import is_tech_or_remote_signal
from src.extraction.field_normalizer import humanize_slug
from src.providers.board_adapters import BOARD_ADAPTERS
from src.safety.url_safety import (
    UnsafeRedirectError,
    create_ssrf_safe_async_client,
    fetch_public_https_bytes,
)
from src.storage.company_board_registry import (
    CompanyBoard,
    CompanyBoardRegistry,
    build_canonical_board_url,
    evaluate_auto_discovery_guard,
)
from src.storage.db_conn import DB_ERRORS
from src.storage.registry_schema import BoardCandidateInput

SINGLE_GET_DISCOVERY_PROVIDERS: tuple[str, ...] = (
    "greenhouse",
    "ashby",
    "lever",
    "recruitee",
    "teamtailor",
    "pinpointhq",
)

_COMMON_CRAWL_PREFIXES: dict[str, tuple[str, ...]] = {
    "greenhouse": ("boards.greenhouse.io/*", "job-boards.greenhouse.io/*"),
    "ashby": ("jobs.ashbyhq.com/*",),
    "lever": ("jobs.lever.co/*",),
    "recruitee": ("*.recruitee.com/*",),
    "teamtailor": ("*.teamtailor.com/*",),
    "pinpointhq": ("*.pinpointhq.com/*",),
}

_CRTSH_DOMAINS: dict[str, str] = {
    "recruitee": "recruitee.com",
    "teamtailor": "teamtailor.com",
    "pinpointhq": "pinpointhq.com",
}

_DISCOVERY_DENY_SUBDOMAINS: frozenset[str] = frozenset(
    {"www", "api", "app", "admin", "blog", "docs", "help", "support", "status", "mail", "cdn", "static", "assets", "developers", "dashboard", "auth", "login", "signup", "careers", "jobs"}
)

_NON_SLUG_FIRST_SEGMENTS: frozenset[str] = frozenset(
    {"embed", "api", "v1", "v0", "jobs", "search", "about", "privacy", "terms", "static", "assets"}
)


@dataclass(frozen=True)
class SlugCandidate:
    ats_provider: str
    board_token: str
    source: str
    sample_url: str | None = None


@dataclass
class SlugDiscoveryResult:
    candidates_found: int = 0
    candidates_probed: int = 0
    boards_registered: int = 0
    rejected_empty: int = 0
    rejected_low_signal: int = 0
    rejected_failed: int = 0
    paused_reason: str | None = None
    registered_boards: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    duration_ms: int = 0


def parse_cdx_url_to_slug(provider: str, raw_url: str) -> str | None:
    """Extract a validated ATS board slug from a Common Crawl CDX URL string."""
    if not raw_url:
        return None
    parsed_ats = parse_ats_url(raw_url)
    if parsed_ats and parsed_ats.ats == provider and parsed_ats.company_slug:
        slug = parsed_ats.company_slug.strip().lower()
        return slug if is_valid_board_slug(provider, slug) else None

    try:
        u = urlparse(raw_url if "://" in raw_url else f"https://{raw_url}")
    except ValueError:
        return None
    host = (u.hostname or "").strip().lower()
    if not host:
        return None

    if provider in ("greenhouse", "ashby", "lever"):
        segs = [s for s in u.path.split("/") if s]
        if not segs:
            return None
        cand = segs[0].strip().lower()
        if cand in _NON_SLUG_FIRST_SEGMENTS:
            return None
        return cand if is_valid_board_slug(provider, cand) else None

    suffix_map = {
        "recruitee": ".recruitee.com",
        "teamtailor": ".teamtailor.com",
        "pinpointhq": ".pinpointhq.com",
    }
    suffix = suffix_map.get(provider)
    if suffix and host.endswith(suffix):
        sub = host[: -len(suffix)].strip(".")
        if sub and "." not in sub and sub not in _DISCOVERY_DENY_SUBDOMAINS:
            return sub if is_valid_board_slug(provider, sub) else None
    return None


def parse_crtsh_entries(provider: str, payload_bytes: bytes, *, limit: int = 100) -> list[SlugCandidate]:
    """Parse ``crt.sh`` JSON output into deduplicated ``SlugCandidate`` items."""
    suffix = f".{_CRTSH_DOMAINS[provider]}"
    data = json.loads(payload_bytes.decode("utf-8", errors="replace"))
    if not isinstance(data, list):
        return []
    seen: set[str] = set()
    out: list[SlugCandidate] = []
    for row in data:
        if not isinstance(row, dict):
            continue
        raw_names = str(row.get("name_value") or "")
        for name in raw_names.splitlines():
            clean = name.strip().lower().lstrip("*.")
            if not clean.endswith(suffix):
                continue
            sub = clean[: -len(suffix)].strip(".")
            if not sub or "." in sub or sub in _DISCOVERY_DENY_SUBDOMAINS:
                continue
            if not re.match(r"^[a-z0-9][a-z0-9-]{1,62}$", sub):
                continue
            if sub in seen or not is_valid_board_slug(provider, sub):
                continue
            seen.add(sub)
            out.append(
                SlugCandidate(
                    ats_provider=provider,
                    board_token=sub,
                    source="crtsh",
                    sample_url=build_canonical_board_url(provider, sub),
                )
            )
            if len(out) >= limit:
                return out
    return out


async def fetch_common_crawl_slugs(
    client: httpx.AsyncClient,
    *,
    providers: tuple[str, ...] = SINGLE_GET_DISCOVERY_PROVIDERS,
    max_per_provider: int = 80,
) -> list[SlugCandidate]:
    """Discover ATS board slugs from the latest public Common Crawl CDX index."""
    results: list[SlugCandidate] = []
    try:
        st, body, _, _ = await fetch_public_https_bytes(
            client,
            "https://index.commoncrawl.org/collinfo.json",
            timeout=15.0,
            max_bytes=1024 * 1024,
        )
        if st >= 400:
            return results
        collections = json.loads(body.decode("utf-8", errors="replace"))
        if not isinstance(collections, list) or not collections:
            return results
        cdx_api = str(collections[0].get("cdx-api") or "").strip()
        if not cdx_api.startswith("https://"):
            return results
    except (httpx.HTTPError, UnsafeRedirectError, ResponseTooLargeError, ValueError, OSError):
        return results

    seen: set[tuple[str, str]] = set()
    for provider in providers:
        prefixes = _COMMON_CRAWL_PREFIXES.get(provider, ())
        prov_count = 0
        for prefix in prefixes:
            if prov_count >= max_per_provider:
                break
            cdx_url = (
                f"{cdx_api}?url={quote(prefix, safe='')}"
                f"&output=json&fl=url&collapse=urlkey&limit={max_per_provider * 3}"
            )
            try:
                st, raw, _, _ = await fetch_public_https_bytes(
                    client, cdx_url, timeout=20.0, max_bytes=4 * 1024 * 1024
                )
                if st >= 400:
                    continue
                for line in raw.decode("utf-8", errors="replace").splitlines():
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        rec = json.loads(line)
                    except ValueError:
                        continue
                    raw_u = str(rec.get("url") or "").strip()
                    slug = parse_cdx_url_to_slug(provider, raw_u)
                    if not slug or (provider, slug) in seen:
                        continue
                    seen.add((provider, slug))
                    results.append(
                        SlugCandidate(
                            ats_provider=provider,
                            board_token=slug,
                            source="common_crawl",
                            sample_url=raw_u or build_canonical_board_url(provider, slug),
                        )
                    )
                    prov_count += 1
                    if prov_count >= max_per_provider:
                        break
            except (httpx.HTTPError, UnsafeRedirectError, ResponseTooLargeError, ValueError, OSError):
                continue
    return results


async def fetch_crtsh_slugs(
    client: httpx.AsyncClient,
    *,
    providers: tuple[str, ...] = ("recruitee", "teamtailor", "pinpointhq"),
    max_per_provider: int = 80,
) -> list[SlugCandidate]:
    """Discover subdomain-based ATS board slugs from Certificate Transparency (crt.sh)."""
    out: list[SlugCandidate] = []
    for provider in providers:
        domain = _CRTSH_DOMAINS.get(provider)
        if not domain:
            continue
        url = f"https://crt.sh/?q=%25.{domain}&output=json"
        try:
            st, raw, _, _ = await fetch_public_https_bytes(
                client, url, timeout=25.0, max_bytes=8 * 1024 * 1024
            )
            if st >= 400 or not raw:
                continue
            out.extend(parse_crtsh_entries(provider, raw, limit=max_per_provider))
        except (httpx.HTTPError, UnsafeRedirectError, ResponseTooLargeError, ValueError, OSError):
            continue
    return out


def harvest_slugs_from_db(
    registry: CompanyBoardRegistry,
    *,
    allowed_providers: frozenset[str] = frozenset((*SINGLE_GET_DISCOVERY_PROVIDERS, "workable")),
    limit: int = 200,
) -> list[SlugCandidate]:
    """Extract unmonitored ATS slugs from existing monitored_jobs apply/source URLs ($0)."""
    seen: set[tuple[str, str]] = set()
    out: list[SlugCandidate] = []
    try:
        with registry._get_connection() as conn:
            existing_rows = conn.execute(
                "SELECT LOWER(ats_provider), LOWER(board_token) FROM company_boards"
            ).fetchall()
            existing = {(str(p), str(t)) for p, t in existing_rows if p and t}
            url_rows = conn.execute(
                "SELECT apply_url, source_url FROM monitored_jobs "
                "WHERE status = 'active' AND (apply_url IS NOT NULL OR source_url IS NOT NULL) "
                "ORDER BY first_discovered_at DESC LIMIT 2500"
            ).fetchall()
    except SafetyError:
        raise
    except DB_ERRORS:
        return []

    for apply_u, src_u in url_rows:
        for raw_u in (apply_u, src_u):
            if not raw_u:
                continue
            parsed = parse_ats_url(str(raw_u))
            if not parsed or not parsed.company_slug:
                continue
            prov = parsed.ats.strip().lower()
            slug = parsed.company_slug.strip().lower()
            if prov not in allowed_providers or (prov, slug) in existing or (prov, slug) in seen:
                continue
            if not is_valid_board_slug(prov, slug):
                continue
            seen.add((prov, slug))
            out.append(SlugCandidate(ats_provider=prov, board_token=slug, source="db_harvest", sample_url=str(raw_u)))
            if len(out) >= limit:
                return out
    return out


def score_board_quality(listings: list[Any]) -> tuple[bool, float, str]:
    """Return ``(accepted, tech_remote_ratio, reason)`` to reject empty/non-tech mega-bloat."""
    total = len(listings)
    if total == 0:
        return False, 0.0, "empty"
    signal_hits = sum(
        1
        for job in listings
        if is_tech_or_remote_signal(
            getattr(job, "title", None),
            location=getattr(job, "location", None),
            work_model=getattr(job, "work_model", None),
            department=getattr(job, "department", None),
        )
    )
    ratio = signal_hits / total
    if total > 350 and ratio < 0.25:
        return False, round(ratio, 3), "mega_non_tech_bloat"
    if ratio < 0.15 and signal_hits < 2:
        return False, round(ratio, 3), "low_tech_remote_signal"
    return True, round(ratio, 3), "ok"


async def run_slug_discovery(
    registry: CompanyBoardRegistry,
    *,
    sources: tuple[str, ...] = ("harvest", "common_crawl", "crtsh"),
    max_probes: int = 120,
    max_register: int = 50,
    transport: httpx.AsyncBaseTransport | None = None,
) -> SlugDiscoveryResult:
    """Discover, directly verify, quality-score, and register free ATS board slugs."""
    started = time.monotonic()
    res = SlugDiscoveryResult()

    try:
        with registry._get_connection() as conn:
            b_row = conn.execute(
                "SELECT COUNT(*) FROM company_boards "
                "WHERE monitoring_capability = 'supported' AND verification_status != 'rejected'"
            ).fetchone()
            s_row = conn.execute("SELECT pg_database_size(current_database())").fetchone()
            guard = evaluate_auto_discovery_guard(
                active_supported_boards=int(b_row[0] or 0) if b_row else 0,
                db_size_bytes=int(s_row[0] or 0) if s_row else 0,
            )
            existing_rows = conn.execute(
                "SELECT LOWER(ats_provider), LOWER(board_token) FROM company_boards"
            ).fetchall()
            existing = {(str(p), str(t)) for p, t in existing_rows if p and t}
    except SafetyError:
        raise
    except DB_ERRORS as exc:
        res.errors.append(f"db_guard:{type(exc).__name__}")
        res.duration_ms = int((time.monotonic() - started) * 1000)
        return res

    if guard["paused"]:
        res.paused_reason = guard["reason"]
        res.duration_ms = int((time.monotonic() - started) * 1000)
        return res

    client_kwargs: dict[str, Any] = {"timeout": 20.0}
    if transport is not None:
        client_kwargs["transport"] = transport

    candidates: list[SlugCandidate] = []
    seen_cands: set[tuple[str, str]] = set()

    def _add(items: list[SlugCandidate]) -> None:
        for item in items:
            key = (item.ats_provider, item.board_token)
            if key in existing or key in seen_cands:
                continue
            seen_cands.add(key)
            candidates.append(item)

    if "harvest" in sources:
        _add(harvest_slugs_from_db(registry, limit=max_probes * 2))

    async with create_ssrf_safe_async_client(**client_kwargs) as client:
        if "common_crawl" in sources:
            try:
                _add(await fetch_common_crawl_slugs(client, max_per_provider=max(10, max_probes // 2)))
            except (httpx.HTTPError, ValueError, OSError) as exc:
                res.errors.append(f"common_crawl:{type(exc).__name__}")
        if "crtsh" in sources:
            try:
                _add(await fetch_crtsh_slugs(client, max_per_provider=max(10, max_probes // 2)))
            except (httpx.HTTPError, ValueError, OSError) as exc:
                res.errors.append(f"crtsh:{type(exc).__name__}")

        res.candidates_found = len(candidates)
        probe_list = candidates[: max(0, int(max_probes))]
        sem = asyncio.Semaphore(4)
        to_register: list[BoardCandidateInput] = []

        async def _probe_one(cand: SlugCandidate) -> None:
            if len(to_register) >= max_register:
                return
            adapter = BOARD_ADAPTERS.get(cand.ats_provider)
            board_url = build_canonical_board_url(cand.ats_provider, cand.board_token)
            if not adapter or not board_url:
                return
            temp_board = CompanyBoard(
                id=0,
                company_name=humanize_slug(cand.board_token) or cand.board_token,
                company_slug=cand.board_token,
                ats_provider=cand.ats_provider,
                board_token=cand.board_token,
                board_url=board_url,
                discovery_source=f"slug_indexer:{cand.source}",
                source_posting_url=cand.sample_url,
                first_discovered_at=time.time(),
                last_discovered_at=time.time(),
                verification_status="candidate",
                monitoring_capability="supported",
            )
            async with sem:
                if len(to_register) >= max_register:
                    return
                res.candidates_probed += 1
                try:
                    check = await adapter.check_board(temp_board, client, timeout=12.0)
                except (SafetyError, asyncio.CancelledError):
                    raise
                except Exception:  # broad-except-ok: isolate single bad candidate probe  # noqa: BLE001
                    res.rejected_failed += 1
                    return
                if not check.success or not check.listings:
                    if check.success and not check.listings:
                        res.rejected_empty += 1
                    else:
                        res.rejected_failed += 1
                    return
                accepted, _ratio, reason = score_board_quality(check.listings)
                if not accepted:
                    if reason == "empty":
                        res.rejected_empty += 1
                    else:
                        res.rejected_low_signal += 1
                    return
                comp_name = next(
                    (
                        j.company.strip()
                        for j in check.listings
                        if j.company and j.company.strip().lower() not in ("unknown", "unknown company")
                    ),
                    temp_board.company_name,
                )
                to_register.append(
                    BoardCandidateInput(
                        ats_provider=cand.ats_provider,
                        board_token=cand.board_token,
                        company_name=comp_name,
                        source_url=cand.sample_url or board_url,
                        board_url=board_url,
                        discovery_source=f"slug_indexer:{cand.source}",
                        verified_active_job_count=len(check.listings),
                    )
                )

        await asyncio.gather(*(_probe_one(c) for c in probe_list))

        if to_register:
            registered = registry.register_candidates_batch(
                to_register[:max_register],
                max_per_request=max_register,
            )
            res.boards_registered = registered
            res.registered_boards = [
                f"{b.ats_provider}:{b.board_token}" for b in to_register[:registered]
            ]

    res.duration_ms = int((time.monotonic() - started) * 1000)
    return res


def main() -> None:
    parser = argparse.ArgumentParser(description="Bottom Pot Zero-Credit ATS Slug Indexer")
    parser.add_argument("--max-probes", type=int, default=250)
    parser.add_argument("--max-register", type=int, default=75)
    parser.add_argument("--sources", type=str, default="harvest,common_crawl,crtsh")
    args = parser.parse_args()

    from src.storage.company_board_registry import CompanyBoardRegistry

    registry = CompanyBoardRegistry()
    holder_id = f"gh-slug-{os.getpid()}-{secrets.token_hex(4)}"
    if not registry.acquire_lease("slug_indexer", holder_id, ttl_seconds=900.0):
        print(json.dumps({"ok": True, "skipped": "lease_busy"}))
        return
    try:
        src_tuple = tuple(s.strip().lower() for s in args.sources.split(",") if s.strip())
        out = asyncio.run(
            run_slug_discovery(
                registry,
                sources=src_tuple,
                max_probes=max(1, args.max_probes),
                max_register=max(1, args.max_register),
            )
        )
        logger.info(f"[slug-indexer] complete: {out}")
        print(json.dumps({"ok": True, **out.__dict__}, default=str))
    finally:
        registry.release_lease("slug_indexer", holder_id)


if __name__ == "__main__":
    main()
