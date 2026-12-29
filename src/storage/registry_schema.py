"""PostgreSQL schema DDL and compact job serialization helpers for CompanyBoardRegistry."""

from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from src.core.models import JobListing
from src.extraction.category_classifier import classify_job_category_and_seniority
from src.extraction.field_normalizer import humanize_slug, strip_leaked_board_chrome, to_markdown

MAX_STORED_DESCRIPTION_CHARS = 10000

_HTML_TAG_RE = re.compile(r"<(?:div|p|br|ul|ol|li|h[1-6]|table|script|style|span|section|article|a)\b", re.IGNORECASE)
_EEO_LEGAL_SENTENCE_RE = re.compile(
    r"(?:equal\s+opportunity\s+employer|affirmative\s+action\s+employer|"
    r"without\s+regard\s+to\s+race|protected\s+veteran\s+status|"
    r"california\s+consumer\s+privacy\s+act|"
    r"reasonable\s+accommodations?\s+for\s+individuals\s+with\s+disabilities)",
    re.IGNORECASE,
)
_MULTI_BLANK_RE = re.compile(r"\n{3,}")

# Exclude fields already stored as dedicated SQL columns or reconstructed on read.
_SLIM_CANONICAL_EXCLUDE_FIELDS: frozenset[str] = frozenset(
    {
        "id",
        "provider",
        "ats_source",
        "data_source",
        "title",
        "company",
        "company_slug",
        "location",
        "work_model",
        "employment_type",
        "salary",
        "description",
        "requirements",
        "posted_at",
        "source_url",
        "apply_url",
        "extraction_confidence",
        "category",
        "seniority",
        "field_evidence",
        "scraped_at",
        "first_seen_at",
        "last_verified_at",
        "freshness",
        "query_used",
    }
)


@dataclass
class BoardCandidateInput:
    """Candidate employer ATS board discovered during a search or background feed run."""

    ats_provider: str
    board_token: str
    company_name: str | None = None
    source_url: str | None = None
    board_url: str | None = None
    discovery_source: str = "search"
    company_logo_url: str | None = None
    company_logo_source: str | None = None
    company_logo_verified: bool = False
    verified_active_job_count: int | None = None


def clean_description_for_storage(
    raw: str | None,
    *,
    provider: str | None = None,
    max_chars: int = MAX_STORED_DESCRIPTION_CHARS,
) -> str | None:
    """Strip HTML tags, leaked job-board chrome, and EEO boilerplate while preserving Markdown."""
    if not raw or not isinstance(raw, str):
        return None
    text = raw.strip()
    if not text:
        return None
    if _HTML_TAG_RE.search(text):
        converted = to_markdown(text)
        if converted:
            text = converted
    text = strip_leaked_board_chrome(text, provider=provider)
    if not text:
        return None

    kept_lines: list[str] = []
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped:
            kept_lines.append("")
            continue
        # Only filter standalone EEO boilerplate sentences in prose paragraphs (preserve markdown headings/bullets).
        if stripped.startswith(("#", "-", "*", "|")) or re.match(r"^\d+[.)]\s", stripped):
            if _EEO_LEGAL_SENTENCE_RE.search(stripped) and len(stripped) < 420:
                continue
            kept_lines.append(line.rstrip())
            continue
        sentences = re.split(r"(?<=[.!?])\s+", stripped)
        kept_sents = [s for s in sentences if s.strip() and not _EEO_LEGAL_SENTENCE_RE.search(s)]
        if kept_sents:
            kept_lines.append(" ".join(kept_sents))
    cleaned = _MULTI_BLANK_RE.sub("\n\n", "\n".join(kept_lines)).strip()
    if not cleaned:
        return None
    if len(cleaned) > max_chars:
        cutoff = cleaned.rfind("\n", 0, max_chars)
        if cutoff < max_chars // 2:
            cutoff = cleaned.rfind(" ", 0, max_chars)
        cleaned = cleaned[: cutoff if cutoff > 0 else max_chars].rstrip()
    return cleaned or None


def _parse_salary_column(raw_salary: str | None) -> Any:
    if not raw_salary:
        return None
    trimmed = str(raw_salary).strip()
    if not trimmed:
        return None
    if trimmed.startswith("{") and trimmed.endswith("}"):
        try:
            parsed = json.loads(trimmed)
            if isinstance(parsed, dict):
                return parsed
        except ValueError:
            pass
    return trimmed


def serialize_slim_canonical_json(job: JobListing) -> str:
    """Serialize strictly non-column JobListing metadata (~250–350 bytes typical)."""
    payload = job.model_dump(
        mode="json",
        exclude=_SLIM_CANONICAL_EXCLUDE_FIELDS,
        exclude_none=True,
    )
    # Also omit default False flags to keep rows compact.
    if payload.get("company_logo_verified") is False:
        payload.pop("company_logo_verified", None)
    if payload.get("description_ok") is False:
        payload.pop("description_ok", None)
    if payload.get("work_model_inferred") is False:
        payload.pop("work_model_inferred", None)
    return json.dumps(payload, separators=(",", ":"), sort_keys=True)


def deserialize_monitored_job(
    raw_json: str,
    *,
    description: str | None = None,
    requirements: str | None = None,
    first_discovered_at: float | None = None,
    last_checked_at: float | None = None,
    job_id: str | None = None,
    ats_provider: str | None = None,
    company_slug: str | None = None,
    company_name: str | None = None,
    title: str | None = None,
    location: str | None = None,
    work_model: str | None = None,
    employment_type: str | None = None,
    salary: str | None = None,
    posted_at: str | None = None,
    source_url: str | None = None,
    apply_url: str | None = None,
    confidence_score: float | None = None,
    category: str | None = None,
    seniority: str | None = None,
) -> JobListing:
    """Reconstruct a full JobListing from ultra-slim canonical_json + dedicated SQL columns.

    Fully backward-compatible with legacy full canonical_json rows.
    """
    data = json.loads(raw_json) if raw_json else {}
    if not isinstance(data, dict):
        raise ValueError("monitored_jobs.canonical_json must be a JSON object")

    provider_val = (
        data.get("provider")
        or ats_provider
        or data.get("ats_source")
        or "unknown"
    )
    if job_id is not None and not data.get("id"):
        data["id"] = str(job_id)
    if not data.get("provider"):
        data["provider"] = str(provider_val)
    if not data.get("ats_source"):
        data["ats_source"] = str(provider_val)
    if not data.get("data_source"):
        prov_l = str(provider_val).lower()
        data["data_source"] = "scrape" if prov_l in ("myjobmag", "hotnigerianjobs", "jobberman", "generic_rss", "generic_sitemap") else "api"
    if title is not None and not data.get("title"):
        data["title"] = str(title)
    if company_name is not None and not data.get("company"):
        data["company"] = str(company_name)
    if company_slug is not None and not data.get("company_slug"):
        data["company_slug"] = str(company_slug)
    if location is not None and data.get("location") is None:
        data["location"] = str(location)
    if work_model is not None and data.get("work_model") is None:
        data["work_model"] = str(work_model)
    if employment_type is not None and data.get("employment_type") is None:
        data["employment_type"] = str(employment_type)
    if salary is not None and data.get("salary") is None:
        parsed_sal = _parse_salary_column(salary)
        if parsed_sal is not None:
            data["salary"] = parsed_sal
    if posted_at is not None and data.get("posted_at") is None:
        data["posted_at"] = str(posted_at)
    if source_url is not None and not data.get("source_url"):
        data["source_url"] = str(source_url)
    if apply_url is not None and not data.get("apply_url"):
        data["apply_url"] = str(apply_url)
    if not data.get("apply_url") and data.get("source_url"):
        data["apply_url"] = data["source_url"]
    if not data.get("source_url") and data.get("apply_url"):
        data["source_url"] = data["apply_url"]
    if confidence_score is not None and data.get("extraction_confidence") is None:
        data["extraction_confidence"] = float(confidence_score)
    if category is not None and data.get("category") is None:
        data["category"] = str(category)
    if seniority is not None and data.get("seniority") is None:
        data["seniority"] = str(seniority)
    if "query_used" not in data:
        data["query_used"] = ""
    if "description" not in data and description is not None:
        data["description"] = description
    if "requirements" not in data and requirements is not None:
        data["requirements"] = requirements
    if data.get("work_model_source") == "location_inferred":
        data["work_model_inferred"] = True
    if "scraped_at" not in data:
        ts = (
            float(last_checked_at)
            if last_checked_at is not None and float(last_checked_at) > 0
            else (
                float(first_discovered_at)
                if first_discovered_at is not None and float(first_discovered_at) > 0
                else time.time()
            )
        )
        data["scraped_at"] = datetime.fromtimestamp(ts, tz=timezone.utc).isoformat()
    return JobListing.model_validate(data)


def extract_monitored_job_fields(job: JobListing) -> dict[str, Any]:
    """Extract normalized, compact column values for ``monitored_jobs`` upserts."""
    job_id = job.id.strip()
    provider = (job.ats_source or job.provider or "unknown").strip().lower()
    company_slug = job.company_slug or (job.id.split(":")[1] if ":" in job.id else "")
    company_name = job.company or humanize_slug(company_slug)
    title = job.title.strip()
    location = job.location.strip() if job.location else None

    salary_str: str | None = None
    if job.salary:
        if hasattr(job.salary, "model_dump_json"):
            salary_str = job.salary.model_dump_json(exclude_none=True)
        else:
            salary_str = str(job.salary)

    cleaned_desc = clean_description_for_storage(job.description, provider=provider)

    reqs_str: str | None = None
    if job.requirements:
        candidate_reqs = (
            json.dumps(job.requirements)
            if isinstance(job.requirements, list)
            else str(job.requirements).strip()
        )
        # Avoid duplicating requirements bytes already embedded inside description.
        if candidate_reqs and (not cleaned_desc or candidate_reqs[:120].lower() not in cleaned_desc.lower()):
            reqs_str = candidate_reqs[:4000]

    cat, sen = (job.category, job.seniority)
    if not cat or not sen:
        det_cat, det_sen = classify_job_category_and_seniority(
            title,
            department=job.department,
            employment_type=job.employment_type,
        )
        cat = cat or det_cat
        sen = sen or det_sen

    if job.work_model_source == "location_inferred":
        job.work_model_inferred = True

    posted_at_iso = job.posted_at.isoformat() if job.posted_at else None
    source_url = job.source_url or job.apply_url or ""
    apply_url = job.apply_url or job.source_url or ""
    confidence = float(job.extraction_confidence) if job.extraction_confidence is not None else None

    return {
        "job_id": job_id,
        "provider": provider,
        "company_slug": company_slug,
        "company_name": company_name,
        "title": title,
        "location": location,
        "work_model": job.work_model,
        "emp_type": job.employment_type,
        "salary_str": salary_str,
        "desc": cleaned_desc,
        "reqs_str": reqs_str,
        "posted_at_iso": posted_at_iso,
        "source_url": source_url,
        "apply_url": apply_url,
        "confidence": confidence,
        "evidence_str": None,
        "category": cat,
        "seniority": sen,
        "canonical_json": serialize_slim_canonical_json(job),
    }


def ensure_postgres_registry_schema(conn: Any, monitorable_providers: frozenset[str]) -> None:
    """Create CompanyBoardRegistry tables and GIN/feed indexes in PostgreSQL."""
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS company_boards (
            id SERIAL PRIMARY KEY,
            company_name TEXT NOT NULL,
            company_slug TEXT NOT NULL,
            ats_provider TEXT NOT NULL,
            board_token TEXT NOT NULL,
            board_url TEXT NOT NULL,
            discovery_source TEXT NOT NULL,
            source_posting_url TEXT,
            first_discovered_at DOUBLE PRECISION NOT NULL,
            last_discovered_at DOUBLE PRECISION NOT NULL,
            verification_status TEXT NOT NULL DEFAULT 'candidate',
            monitoring_capability TEXT NOT NULL DEFAULT 'unsupported',
            last_successful_check DOUBLE PRECISION,
            next_scheduled_check DOUBLE PRECISION,
            failure_count INTEGER NOT NULL DEFAULT 0,
            polling_priority INTEGER NOT NULL DEFAULT 1,
            etag TEXT,
            last_modified TEXT,
            content_fingerprint TEXT,
            active_job_count INTEGER DEFAULT 0,
            company_logo_url TEXT,
            company_logo_source TEXT,
            company_logo_verified INTEGER NOT NULL DEFAULT 0,
            company_logo_updated_at DOUBLE PRECISION,
            company_logo_checked_at DOUBLE PRECISION,
            UNIQUE(ats_provider, board_token)
        )
        """
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_boards_provider_token ON company_boards(ats_provider, board_token)"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_boards_monitor ON company_boards(verification_status, monitoring_capability, next_scheduled_check)"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_boards_company_slug ON company_boards(company_slug)"
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS monitored_jobs (
            job_id TEXT PRIMARY KEY,
            board_id INTEGER REFERENCES company_boards(id),
            ats_provider TEXT NOT NULL,
            company_slug TEXT NOT NULL,
            company_name TEXT NOT NULL,
            title TEXT NOT NULL,
            location TEXT,
            work_model TEXT,
            employment_type TEXT,
            salary TEXT,
            description TEXT,
            requirements TEXT,
            posted_at TEXT,
            first_discovered_at DOUBLE PRECISION NOT NULL,
            last_checked_at DOUBLE PRECISION NOT NULL,
            source_url TEXT NOT NULL,
            apply_url TEXT,
            confidence_score DOUBLE PRECISION,
            source_evidence TEXT,
            status TEXT NOT NULL DEFAULT 'active',
            content_fingerprint TEXT,
            canonical_json TEXT,
            detail_status TEXT NOT NULL DEFAULT 'hydrated',
            detail_last_hydrated_at DOUBLE PRECISION,
            detail_retry_count INTEGER NOT NULL DEFAULT 0,
            detail_next_retry_at DOUBLE PRECISION,
            detail_last_error TEXT,
            widget_location_signature TEXT,
            listing_item_hash TEXT,
            missing_confirmation_count INTEGER NOT NULL DEFAULT 0,
            missing_first_seen_at DOUBLE PRECISION,
            category TEXT,
            seniority TEXT,
            title_search_vector tsvector GENERATED ALWAYS AS (
                to_tsvector(
                    'simple',
                    coalesce(title, '') || ' ' ||
                    coalesce(company_name, '') || ' ' ||
                    replace(coalesce(title, ''), '-', '') || ' ' ||
                    replace(coalesce(company_name, ''), '-', '')
                )
            ) STORED
        )
        """
    )
    conn.execute("ALTER TABLE monitored_jobs ADD COLUMN IF NOT EXISTS category TEXT")
    conn.execute("ALTER TABLE monitored_jobs ADD COLUMN IF NOT EXISTS seniority TEXT")
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_monitored_jobs_board ON monitored_jobs(board_id, status)"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_monitored_jobs_provider ON monitored_jobs(ats_provider, status)"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_monitored_jobs_status ON monitored_jobs(status)"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_monitored_jobs_dates ON monitored_jobs(status, first_discovered_at DESC)"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_monitored_jobs_feed "
        "ON monitored_jobs(status, first_discovered_at DESC) WHERE status = 'active'"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_monitored_jobs_active_cat "
        "ON monitored_jobs(category, work_model, first_discovered_at DESC) WHERE status = 'active'"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_monitored_jobs_active_seniority "
        "ON monitored_jobs(seniority, first_discovered_at DESC) WHERE status = 'active'"
    )
    has_title_vec = conn.execute(
        """
        SELECT 1
        FROM information_schema.columns
        WHERE table_schema = current_schema()
          AND table_name = 'monitored_jobs'
          AND column_name = 'title_search_vector'
        LIMIT 1
        """
    ).fetchone()
    if has_title_vec:
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_monitored_jobs_title_search_vec "
            "ON monitored_jobs USING GIN (title_search_vector) WHERE status = 'active'"
        )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS monitor_leases (
            lease_name TEXT PRIMARY KEY,
            holder_id TEXT NOT NULL,
            acquired_at DOUBLE PRECISION NOT NULL,
            expires_at DOUBLE PRECISION NOT NULL
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS registry_meta (
            key TEXT PRIMARY KEY,
            value INTEGER NOT NULL
        )
        """
    )
    conn.execute(
        "INSERT INTO registry_meta (key, value) VALUES ('store_version', 1) ON CONFLICT (key) DO NOTHING"
    )
    if monitorable_providers:
        placeholders = ",".join("?" for _ in monitorable_providers)
        conn.execute(
            f"""
            UPDATE company_boards
            SET monitoring_capability = 'supported',
                next_scheduled_check = COALESCE(next_scheduled_check, 0.0)
            WHERE ats_provider IN ({placeholders})
              AND monitoring_capability IN ('unsupported', 'provisional')
            """,
            tuple(sorted(monitorable_providers)),
        )
    conn.commit()
