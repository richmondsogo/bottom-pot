from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
from typing import Literal, Optional

from pydantic import (
    BaseModel,
    ConfigDict,
    EmailStr,
    Field,
    computed_field,
    field_validator,
    model_validator,
)

from src.core.clock import utc_now
from src.extraction.domain_extractor import extract_registrable_domain, resolve_company_domain
from src.extraction.freshness import FreshnessTier, compute_freshness

# ---------------------------------------------------------------------------
# Existing models — DO NOT MODIFY FIELD NAMES (CLI depends on these)
# ---------------------------------------------------------------------------


class SearchParams(BaseModel):
    """
    I created this class to hold all the parameters for a job search. You can think of it as a blueprint
    for what the user wants to search for. I use Pydantic so that I can validate the inputs easily.
    For example, job_title is required, but location is optional. I designed it this way because
    not every search needs a location, but every search needs a job title.
    """

    job_title: str  # This is the main thing we're searching for, like "Data Engineer"
    location: Optional[str] = None  # If you want to add a city or region, put it here. not here literally but use that data field.
    salary_min: Optional[int] = None  # Minimum salary in dollars, I add this to the query if provided. cant be working minimum wage lol.
    experience_level: Optional[str] = None  # Like "senior" or "entry", I map this to text
    exclude_keywords: Optional[list[str]] = []  # Words you don't want in results, I exclude them
    max_results: int = 100  # I cap the results at this number to avoid too much data
    remote: Optional[bool] = None  # True for remote only, False to exclude remote, None for both
    days_back: Optional[int] = 7  # How many days back to search, I use this for date filtering
    country_code: Optional[str] = None  # For Google geolocation, like "us" for US results
    applicant_country: Optional[str] = None  # ISO 3166-1 alpha-2 applicant work-from country, e.g. "NG", "DE", "US"
    # ── New fields (added for API layer — backward compat: have defaults) ─
    include_nigerian_sites: bool = True
    live_discovery: Optional[bool] = None


class ATSConfig(BaseModel):
    """
    I defined this to represent each ATS platform. Each platform has a name, site operator for Google site: search,
    and a human-readable label. I use this to configure which platforms to search.
    """

    name: str  # Short name like "greenhouse"
    site_operator: str  # The domain part, like "greenhouse.io"
    label: str  # Friendly name, like "Greenhouse"


class RawSearchResults(BaseModel):
    """
    This is what I store for each search result. I included the URL, title, snippet, which ATS it came from,
    the query that found it, and when I scraped it. I use this to track everything.
    """

    url: str  # The job posting URL
    title: str  # The job title from the search result
    snippet: Optional[str]  # A preview text from Google
    ats_source: str  # Which platform, like "greenhouse"
    query_used: str  # The exact Google query I used
    scraped_at: datetime = Field(default_factory=utc_now)  # Timestamp when I got this result


# ---------------------------------------------------------------------------
# New models — added for the FastAPI layer
# ---------------------------------------------------------------------------


class JobListing(BaseModel):
    model_config = ConfigDict(extra="allow")

    # ── Identity ──────────────────────────────────────────────────────
    id: str
    # ATS jobs: "{provider}:{company_slug}:{job_id}"
    # Scraped jobs: "sha256(apply_url)[:16]"

    # ── Provider metadata ─────────────────────────────────────────────
    provider: str
    # One of: "greenhouse" | "lever" | "ashby" | "smartrecruiters"
    # "workable" | "bamboohr" | "recruitee"
    # "jobberman" | "myjobmag" | "ngcareers" | "hotnigerianJobs"

    data_source: Literal["api", "scrape", "snippet"]
    # "api"     → fetched from ATS JSON API (most complete)
    # "scrape"  → extracted from HTML (Nigerian sites)
    # "snippet" → fallback: Serper snippet only (least complete)

    # ── Job data ──────────────────────────────────────────────────────
    title: str
    company: str
    company_slug: str | None = None
    company_logo_url: str | None = None
    company_logo_source: str | None = None
    company_logo_verified: bool = False
    company_domain: str | None = None
    company_domain_source: str | None = None
    location: str | None = None
    raw_location: str | None = None
    is_remote: bool | None = None
    employment_type: str | None = None
    work_model: str | None = None
    work_model_source: str | None = None
    work_model_evidence: str | None = None
    work_model_inferred: bool = False
    raw_workplace_type: str | None = None
    department: str | None = None
    category: str | None = None
    seniority: str | None = None
    # "full_time" | "contract" | "part_time" | None

    # ── Extracted content (Phase 1) ───────────────────────────────────
    salary: JobSalary | str | None = None
    description: str | None = None
    description_ok: bool = False
    requirements: str | None = None
    extraction_confidence: float | None = None
    field_evidence: list[FieldEvidence] | None = None
    eligibility: JobEligibility | None = None

    # ── Dates ─────────────────────────────────────────────────────────
    posted_at: datetime | None = None
    first_seen_at: datetime | None = None
    last_verified_at: datetime | None = None
    scraped_at: datetime
    evergreen_signal: str | None = None
    freshness: FreshnessTier | None = None

    # ── Links ─────────────────────────────────────────────────────────
    apply_url: str
    source_url: str  # original Serper URL — keep for debugging
    listing_url: Optional[str] = None

    # ── Search context ────────────────────────────────────────────────
    query_used: str
    ats_source: str  # backward compat alias for provider
    source_record_id: Optional[str] = Field(default=None, exclude=True)
    aliases: list[str] = Field(default_factory=list, exclude=True)
    # extraction_outcome and degraded_from are set dynamically via extra="allow" only on degraded fallbacks

    # ── Computed ──────────────────────────────────────────────────────
    @model_validator(mode="after")
    def _compute_confidence(self) -> "JobListing":
        """Deterministic legacy scalar confidence derived from fixed core fields."""
        if self.extraction_confidence is not None:
            return self
        from src.extraction.confidence_policy import compute_legacy_scalar_confidence
        scores: dict[CanonicalJobField, float] = {}
        is_snippet = self.data_source == "snippet"
        if self.title:
            scores[CanonicalJobField.TITLE] = 0.30 if is_snippet else 0.90
        if self.company and self.company != "Unknown":
            scores[CanonicalJobField.COMPANY] = 0.30 if is_snippet else 0.90
        if self.location:
            scores[CanonicalJobField.LOCATION] = 0.30 if is_snippet else 0.70
        if self.apply_url:
            scores[CanonicalJobField.APPLY_URL] = 0.70 if is_snippet else 0.90
        if self.description and not is_snippet:
            scores[CanonicalJobField.DESCRIPTION] = 0.90 if self.description_ok else 0.70
        self.extraction_confidence = compute_legacy_scalar_confidence(scores)
        return self

    @model_validator(mode="after")
    def _compute_freshness(self) -> "JobListing":
        """Derive normalized freshness tier from evergreen signal, posted_at, or first_seen_at."""
        self.freshness = compute_freshness(
            posted_at=self.posted_at,
            first_seen_at=self.first_seen_at,
            evergreen_signal=self.evergreen_signal,
            explicit_freshness=self.freshness,
        )
        return self

    @model_validator(mode="after")
    def _resolve_company_domain(self) -> "JobListing":
        """Populate verified company_domain from catalog or employer-owned apply_url host."""
        if self.company_domain is not None:
            cleaned = extract_registrable_domain(self.company_domain)
            if cleaned:
                self.company_domain = cleaned
                if not self.company_domain_source:
                    self.company_domain_source = "explicit"
                return self
            self.company_domain = None
            self.company_domain_source = None

        domain, source = resolve_company_domain(
            provider=self.provider or self.ats_source,
            company_slug=self.company_slug,
            apply_url=self.apply_url,
        )
        if domain:
            self.company_domain = domain
            self.company_domain_source = source
        return self

    @computed_field
    @property
    def freshness_label(self) -> str:
        if not self.posted_at:
            return "Date not listed"
        posted = self.posted_at if self.posted_at.tzinfo is not None else self.posted_at.replace(tzinfo=timezone.utc)
        now = utc_now()
        days = max(0, (now - posted).days)
        if days == 0:
            return "Today"
        if days == 1:
            return "Yesterday"
        if days < 7:
            return f"{days} days ago"
        if days < 14:
            return "1 week ago"
        if days < 21:
            return "2 weeks ago"
        if days < 28:
            return "3 weeks ago"
        months = max(1, days // 30)
        return f"{months} month{'s' if months > 1 else ''} ago"


class SearchResponse(BaseModel):
    """DEPRECATED (Step 22a): Search operates exclusively via streaming SSE (ResultsBatch/DoneEvent).
    Retained solely for backward compatibility.
    """
    query: str
    total: int
    search_time_ms: int
    results: list[JobListing]
    providers_searched: list[str]
    providers_skipped: list[str]
    serper_queries_used: int
    cached: bool


class SubscribeRequest(BaseModel):
    email: EmailStr
    search_query: str | None = Field(default=None, max_length=200)
    consent: bool = False


# ── SSE event payloads ────────────────────────────────────────────────


class ResultsBatch(BaseModel):
    batch: list[JobListing]
    total_so_far: int


class ProviderOutcomeSummary(BaseModel):
    counts: dict[str, int] = Field(default_factory=dict)
    partial: bool = False


class DoneEvent(BaseModel):
    total: int
    search_time_ms: int
    serper_queries_used: int
    providers_searched: list[str]
    providers_skipped: list[str]
    cached: bool
    dropped_count: dict[str, int] = Field(default_factory=dict)
    serper_calls: int = 0
    serper_cache_hits: int = 0
    pages_fetched: int = 0
    budget_exhausted: bool = False
    message: str | None = None
    provider_outcomes: Optional[dict[str, ProviderOutcomeSummary]] = None
    partial: bool = False
    timed_out: bool = False
    unavailable_source_count: int = 0
    monitored_store_duration_ms: Optional[int] = None
    direct_board_routing_duration_ms: Optional[int] = None
    index_only: bool = False


class ErrorEvent(BaseModel):
    message: str
    code: str


# ── Canonical Contract Models ──────────────────────────────────────────


class ExtractionMethod(str, Enum):
    ATS_API = "ats_api"
    SCRAPE = "scrape"
    JSON_LD = "json_ld"
    DOM = "dom"
    SNIPPET = "snippet"


EligibilityFactDimension = Literal[
    "physical_location",
    "allowed_residence",
    "excluded_residence",
    "global_remote",
    "citizenship",
    "security_clearance",
    "work_authorization",
    "visa_sponsorship",
    "payroll_requirement",
    "relocation_required",
    "relocation_assistance",
    "employment_arrangement",
    "timezone",
    "hybrid_attendance",
]
EmploymentArrangement = Literal["employee", "contractor", "eor"]
VisaSponsorshipStatus = Literal["available", "not_available", "conditional"]
EligibilityStatus = Literal[
    "eligible",
    "likely_open",
    "likely_restricted",
    "restricted",
    "unknown",
]
EligibilityClassification = Literal[
    "worldwide",
    "country_restricted",
    "region_restricted",
    "onsite_or_hybrid_local",
    "work_auth_disclosed",
    "unknown",
]
WorkArrangement = Literal["remote", "hybrid", "onsite", "unknown"]


class ApplicantEligibilityAssessment(BaseModel):
    """Country-evaluated applicant eligibility projection computed from underlying restrictions."""

    applicant_country_code: str
    applicant_country_name: str
    status: EligibilityStatus
    reason: str | None = None
    work_arrangement: WorkArrangement = "unknown"
    summary_label: str | None = None


class EligibilityFact(BaseModel):
    """Single observed geographic or work-authorization fact with literal source provenance."""

    dimension: EligibilityFactDimension
    value: str
    raw_snippet: str
    method: ExtractionMethod
    provider_field_name: str | None = None


class JobEligibility(BaseModel):
    """Conservative, provenance-tracked geographic and employment eligibility assessment."""

    model_config = ConfigDict(extra="allow")

    classification: EligibilityClassification | None = None
    physical_location_country: str | None = None
    physical_location_country_code: str | None = None
    allowed_residence_countries: list[str] | None = None
    allowed_country_codes: list[str] | None = None
    excluded_residence_countries: list[str] | None = None
    excluded_country_codes: list[str] | None = None
    allowed_regions: list[str] | None = None
    excluded_regions: list[str] | None = None
    residence_restriction_confirmed: bool | None = None
    global_remote_explicit: bool | None = None
    pan_regional_remote_confirmed: bool | None = None
    hybrid_attendance_confirmed: bool | None = None
    citizenship_requirements: list[str] | None = None
    security_clearance_required: str | None = None
    work_authorization_required: list[str] | None = None
    visa_sponsorship_status: VisaSponsorshipStatus | None = None
    payroll_requirements: list[str] | None = None
    relocation_required: bool | None = None
    relocation_assistance: bool | None = None
    employment_arrangement: EmploymentArrangement | None = None
    timezone_requirements: str | None = None
    evidence_url: str | None = None
    evidence_excerpt: str | None = None
    source: str | None = None
    confidence: float | None = None
    verified_at: datetime | None = None
    applicant_assessment: ApplicantEligibilityAssessment | None = None
    objective_scope_label: str | None = None
    nigeria_eligible: bool | None = None
    nigeria_eligibility_reason: str | None = None
    us_benefits_clues: bool | None = None
    local_currency_code: str | None = None
    global_friendly_clues: bool | None = None
    likely_country_lock: str | None = None
    facts: list[EligibilityFact] = Field(default_factory=list)

    @field_validator("visa_sponsorship_status", mode="before")
    @classmethod
    def _normalize_legacy_visa_status(cls, value: object) -> object:
        """Accept legacy cached 'undisclosed'/'unknown' values as None without 422."""
        if isinstance(value, str):
            cleaned = value.strip().lower()
            if not cleaned or cleaned in ("undisclosed", "unknown"):
                return None
        return value

    @field_validator("employment_arrangement", mode="before")
    @classmethod
    def _normalize_legacy_employment_arrangement(cls, value: object) -> object:
        """Accept legacy cached 'unknown'/'undisclosed' values as None without 422."""
        if isinstance(value, str):
            cleaned = value.strip().lower()
            if not cleaned or cleaned in ("unknown", "undisclosed"):
                return None
        return value


class CanonicalJobField(str, Enum):
    TITLE = "title"
    COMPANY = "company"
    COMPANY_LOGO = "company_logo"
    LOCATION = "location"
    RAW_LOCATION = "raw_location"
    WORK_MODEL = "work_model"
    SALARY = "salary"
    EMPLOYMENT_TYPE = "employment_type"
    DESCRIPTION = "description"
    POSTED_AT = "posted_at"
    APPLY_URL = "apply_url"
    ELIGIBILITY = "eligibility"


class ValidationStatus(str, Enum):
    ACCEPTED = "accepted"
    REJECTED = "rejected"
    SUSPECT = "suspect"


class JobSalary(BaseModel):
    minimum: Optional[int] = None
    maximum: Optional[int] = None
    currency: Optional[str] = None
    period: Optional[str] = None
    raw_text: Optional[str] = None
    source: Optional[str] = None

    @model_validator(mode="after")
    def _validate_salary(self) -> "JobSalary":
        if self.minimum is None and self.maximum is None:
            raise ValueError("Either minimum or maximum must be provided")
        if self.minimum is not None and self.minimum < 0:
            raise ValueError("Minimum salary must be non-negative")
        if self.maximum is not None and self.maximum < 0:
            raise ValueError("Maximum salary must be non-negative")
        if self.minimum is not None and self.maximum is not None and self.minimum > self.maximum:
            raise ValueError("Minimum salary cannot exceed maximum")
        return self


class FieldEvidence(BaseModel):
    field: CanonicalJobField
    normalized_value: Optional[object] = None
    raw_value: object
    method: ExtractionMethod
    provider: Optional[str] = None
    source_url: Optional[str] = None
    provider_field_name: Optional[str] = None
    validation_status: ValidationStatus = ValidationStatus.ACCEPTED
    confidence_score: Optional[float] = None
    reason: Optional[str] = None


class FieldValidation(BaseModel):
    field: CanonicalJobField
    status: ValidationStatus
    reason: Optional[str] = None


class FieldConfidence(BaseModel):
    field: CanonicalJobField
    score: float
    reason: Optional[str] = None


class CanonicalJob(BaseModel):
    model_config = ConfigDict(extra="allow")

    id: str = ""
    source_record_id: Optional[str] = None
    aliases: list[str] = Field(default_factory=list)
    source: str
    source_url: str
    application_url: str
    title: str
    company: str
    company_slug: Optional[str] = None
    company_logo_url: Optional[str] = None
    company_logo_source: Optional[str] = None
    company_logo_verified: bool = False
    company_domain: Optional[str] = None
    company_domain_source: Optional[str] = None
    location: Optional[str] = None
    raw_location: Optional[str] = None
    work_model: Optional[str] = None
    work_model_source: Optional[str] = None
    work_model_evidence: Optional[str] = None
    work_model_inferred: bool = False
    raw_workplace_type: Optional[str] = None
    department: Optional[str] = None
    category: Optional[str] = None
    seniority: Optional[str] = None
    employment_type: Optional[str] = None
    salary: Optional[JobSalary] = None
    description: Optional[str] = None
    requirements: Optional[str] = None
    posted_at: Optional[datetime] = None
    first_seen_at: Optional[datetime] = None
    last_verified_at: Optional[datetime] = None
    scraped_at: Optional[datetime] = None
    evergreen_signal: Optional[str] = None
    freshness: Optional[FreshnessTier] = None
    query_used: str = ""
    ats_source: Optional[str] = None
    extraction_confidence: Optional[float] = None
    field_evidence: list[FieldEvidence] = []
    field_validations: list[FieldValidation] = []
    field_confidence: list[FieldConfidence] = []
    eligibility: Optional[JobEligibility] = None

    @model_validator(mode="after")
    def _compute_freshness(self) -> "CanonicalJob":
        """Derive normalized freshness tier from evergreen signal, posted_at, or first_seen_at."""
        self.freshness = compute_freshness(
            posted_at=self.posted_at,
            first_seen_at=self.first_seen_at,
            evergreen_signal=self.evergreen_signal,
            explicit_freshness=self.freshness,
        )
        return self

    @model_validator(mode="after")
    def _resolve_company_domain(self) -> "CanonicalJob":
        """Populate verified company_domain from catalog or employer-owned application_url host."""
        if self.company_domain is not None:
            cleaned = extract_registrable_domain(self.company_domain)
            if cleaned:
                self.company_domain = cleaned
                if not self.company_domain_source:
                    self.company_domain_source = "explicit"
                return self
            self.company_domain = None
            self.company_domain_source = None

        domain, source = resolve_company_domain(
            provider=self.source or self.ats_source,
            company_slug=self.company_slug,
            apply_url=self.application_url,
        )
        if domain:
            self.company_domain = domain
            self.company_domain_source = source
        return self


class EligibilityEvaluateItem(BaseModel):
    """Lightweight job payload sent by clients when switching applicant country cleanly."""

    id: str
    provider: str | None = None
    eligibility: JobEligibility | None = None
    work_model: str | None = None
    location: str | None = None


class EligibilityEvaluateRequest(BaseModel):
    applicant_country: str
    jobs: list[EligibilityEvaluateItem] = Field(default_factory=list, max_length=500)


class EligibilityEvaluateResponse(BaseModel):
    applicant_country_code: str
    assessments: dict[str, ApplicantEligibilityAssessment] = Field(default_factory=dict)


JobListing.model_rebuild()
CanonicalJob.model_rebuild()

