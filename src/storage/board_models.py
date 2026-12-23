"""Data models and canonical URL builders for registered company ATS boards."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass
class CompanyBoard:
    id: int
    company_name: str
    company_slug: str
    ats_provider: str
    board_token: str
    board_url: str
    discovery_source: str
    source_posting_url: str | None
    first_discovered_at: float
    last_discovered_at: float
    verification_status: str  # 'candidate' | 'verified' | 'rejected'
    monitoring_capability: str  # 'supported' | 'unsupported' | 'provisional'
    last_successful_check: float | None = None
    next_scheduled_check: float | None = None
    failure_count: int = 0
    polling_priority: int = 1
    etag: str | None = None
    last_modified: str | None = None
    content_fingerprint: str | None = None
    active_job_count: int = 0
    company_logo_url: str | None = None
    company_logo_source: str | None = None
    company_logo_verified: bool = False
    company_logo_updated_at: float | None = None
    company_logo_checked_at: float | None = None


@dataclass
class MonitoredJobDetailState:
    detail_status: str = "hydrated"
    detail_last_hydrated_at: float | None = None
    detail_retry_count: int = 0
    detail_next_retry_at: float | None = None
    detail_last_error: str | None = None
    widget_location_signature: str | None = None
    listing_item_hash: str | None = None
    missing_confirmation_count: int = 0
    missing_first_seen_at: float | None = None


@dataclass(frozen=True)
class MonitoredJobSummary:
    """Lightweight board-poll projection (zero description, requirements, or canonical_json)."""

    id: str
    source_url: str
    apply_url: str | None = None
    title: str = ""
    location: str | None = None
    work_model: str | None = None
    employment_type: str | None = None
    posted_at: str | None = None
    last_checked_at: float = 0.0
    has_description: bool = False


BOARD_SELECT_COLS = """
    id, company_name, company_slug, ats_provider, board_token,
    board_url, discovery_source, source_posting_url, first_discovered_at,
    last_discovered_at, verification_status, monitoring_capability,
    last_successful_check, next_scheduled_check, failure_count,
    polling_priority, etag, last_modified, content_fingerprint, active_job_count,
    company_logo_url, company_logo_source, company_logo_verified, company_logo_updated_at,
    company_logo_checked_at
"""


def row_to_board(row: tuple) -> CompanyBoard:
    return CompanyBoard(
        id=row[0],
        company_name=row[1],
        company_slug=row[2],
        ats_provider=row[3],
        board_token=row[4],
        board_url=row[5],
        discovery_source=row[6],
        source_posting_url=row[7],
        first_discovered_at=row[8],
        last_discovered_at=row[9],
        verification_status=row[10],
        monitoring_capability=row[11],
        last_successful_check=row[12],
        next_scheduled_check=row[13],
        failure_count=row[14],
        polling_priority=row[15],
        etag=row[16],
        last_modified=row[17],
        content_fingerprint=row[18],
        active_job_count=row[19],
        company_logo_url=row[20] if len(row) > 20 else None,
        company_logo_source=row[21] if len(row) > 21 else None,
        company_logo_verified=bool(row[22]) if len(row) > 22 else False,
        company_logo_updated_at=row[23] if len(row) > 23 else None,
        company_logo_checked_at=row[24] if len(row) > 24 else None,
    )


MONITORABLE_PROVIDERS: frozenset[str] = frozenset(
    {
        "greenhouse",
        "lever",
        "ashby",
        "workable",
        "recruitee",
        "smartrecruiters",
        "teamtailor",
        "personio",
        "pinpointhq",
    }
)

PROVISIONAL_PROVIDERS: frozenset[str] = frozenset({"bamboohr"})


def build_canonical_board_url(ats_provider: str, board_token: str) -> str | None:
    """Build canonical public board URL for a given ATS and token."""
    provider = ats_provider.lower().strip()
    token = board_token.strip()
    templates = {
        "greenhouse": f"https://boards.greenhouse.io/{token}",
        "lever": f"https://jobs.lever.co/{token}",
        "ashby": f"https://jobs.ashbyhq.com/{token}",
        "workable": f"https://apply.workable.com/{token}",
        "smartrecruiters": f"https://jobs.smartrecruiters.com/{token}",
        "bamboohr": f"https://{token}.bamboohr.com/careers",
        "recruitee": f"https://{token}.recruitee.com",
        "jobvite": f"https://jobs.jobvite.com/{token}",
        "teamtailor": f"https://{token}.teamtailor.com",
        "personio": f"https://{token}.jobs.personio.com",
        "pinpointhq": f"https://{token}.pinpointhq.com",
        "jazzhr": f"https://{token}.applytojob.com",
    }
    return templates.get(provider)
