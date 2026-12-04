"""Gemini-assisted eligibility resolution for listings the deterministic extractor leaves ``unknown``.

Runs ONLY in the background enricher (never on the /search path). Every model answer is
accepted only if it quotes the listing verbatim; anything else stays ``unknown`` (ADR 0001).
Results are cached by content fingerprint so a unique description is analysed at most once.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import re
from typing import Any

import httpx
from loguru import logger

from src.core.countries import country_name_for_code, normalize_country_code, normalize_region_name
from src.core.models import JobEligibility, JobListing
from src.core.settings import settings
from src.extraction.eligibility_extractor import (
    _determine_classification,
    evaluate_eligibility_for_country,
)
from src.extraction.eligibility_labels import build_objective_scope_label

PROMPT_VERSION = "v1"
MIN_DESCRIPTION_CHARS = 200
MAX_SLICE_CHARS = 2200
MIN_EVIDENCE_CHARS = 12
GEMINI_ENDPOINT = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"

# Sentences that can state where an applicant must live / be authorised / be based.
_SIGNAL_RE = re.compile(
    r"(remote|hybrid|on-?site|in-?office|office|location|based in|located in|reside|residen|"
    r"eligible|authori[sz]ed|work authori|visa|sponsor|citizen|clearance|time ?zone|timezone|"
    r"\b(?:GMT|UTC|EST|EDT|CST|PST|CET|EAT|WAT)\b|overlap|payroll|W-?2|1099|contractor|"
    r"employer of record|\bEOR\b|entity|countries|worldwide|global|anywhere|relocat|apply from|"
    r"we (?:can|cannot|are unable to|hire)|hiring in|open to)",
    re.IGNORECASE,
)

_HEDGE_RE = re.compile(
    r"\b(prioriti[sz]\w*|prefer\w*|ideal\w*|primarily|mostly|mainly|encourage\w*|bonus|nice to have|"
    r"may consider|case[- ]by[- ]case)\b",
    re.IGNORECASE,
)

SYSTEM_PROMPT = """You label where a job applicant must live or be located, using ONLY the text provided.
Return JSON for every job id. Rules:
- scope="worldwide": text explicitly says applicants from anywhere / any country can apply and work remotely.
- scope="countries": text names the specific country or countries applicants must live in, be authorised to work in, be based in, or attend an office in. For onsite/hybrid roles tied to an office, use the office country. "Authorized to work in X without sponsorship" counts as countries=[X].
- scope="regions": text restricts applicants to a named region (Europe, EMEA, Africa, LATAM, APAC, North America, EU).
- scope="unstated": the text does not clearly say. Marketing copy ("we hire globally" inside perks) about the company is NOT a statement about this role. When unsure use "unstated".
- countries must be ISO 3166-1 alpha-2 codes. regions must be plain region names.
- excluded_countries: countries the text says it cannot hire in.
- open_across_region=true only if the text says remote applicants anywhere across the named region are welcome.
- evidence: ONE exact quote copied character for character from the job description text (never from the "Location:" or "Work model:" header lines). It must be a sentence about where APPLICANTS must live, be based, be authorised to work, or attend an office, or where they may apply from. Sentences about where the company, its teams, customers, offices or users are located are NOT evidence. If scope is unstated, use "".
- A bare city or country in the header with no sentence in the description about onsite/hybrid/remote or residency is "unstated".
- confidence: "high" only when the quote directly states a requirement or permission about the applicant's location. Otherwise "low"."""

_RESPONSE_SCHEMA: dict[str, Any] = {
    "type": "ARRAY",
    "items": {
        "type": "OBJECT",
        "properties": {
            "id": {"type": "STRING"},
            "scope": {"type": "STRING", "enum": ["worldwide", "countries", "regions", "unstated"]},
            "countries": {"type": "ARRAY", "items": {"type": "STRING"}},
            "regions": {"type": "ARRAY", "items": {"type": "STRING"}},
            "excluded_countries": {"type": "ARRAY", "items": {"type": "STRING"}},
            "open_across_region": {"type": "BOOLEAN"},
            "evidence": {"type": "STRING"},
            "confidence": {"type": "STRING", "enum": ["high", "low"]},
        },
        "required": ["id", "scope", "evidence", "confidence"],
    },
}


class GeminiRateLimited(Exception):
    """Raised when the free-tier quota is exhausted so the run stops cleanly."""


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").replace("\u2019", "'").replace("\u2018", "'")).strip().lower()


def _strip_html(text: str) -> str:
    return re.sub(r"<[^>]+>", " ", text or "")


def build_slice(job: JobListing) -> str:
    """Title/location/work model plus sentences around eligibility keywords (cuts tokens ~75%)."""
    body = _strip_html(job.description or "")
    sentences = re.split(r"(?<=[.!?\n])\s+", body)
    keep: list[str] = []
    seen: set[int] = set()
    for i, sent in enumerate(sentences):
        if _SIGNAL_RE.search(sent):
            for j in (i - 1, i, i + 1):
                if 0 <= j < len(sentences) and j not in seen:
                    seen.add(j)
                    keep.append(sentences[j].strip())
    window = " ".join(s for s in keep if s)
    head = f"Location: {job.location or 'n/a'}\nWork model: {job.work_model or 'n/a'}\n"
    return (head + window)[:MAX_SLICE_CHARS]


def fingerprint_for_job(job: JobListing) -> str:
    raw = f"{PROMPT_VERSION}|{_norm(job.location or '')}|{job.work_model or ''}|{_norm(build_slice(job))}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:32]


def is_candidate(job: JobListing) -> bool:
    elig = job.eligibility
    if elig is not None and elig.classification not in (None, "unknown"):
        return False
    return len((job.description or "").strip()) >= MIN_DESCRIPTION_CHARS


def verify_answer(raw: dict[str, Any], job: JobListing) -> dict[str, Any]:
    """Return a normalized, verified fact dict, or ``{"scope": "unstated"}``."""
    unstated: dict[str, Any] = {"scope": "unstated"}
    scope = raw.get("scope")
    if scope not in ("worldwide", "countries", "regions") or raw.get("confidence") != "high":
        return unstated
    evidence = str(raw.get("evidence") or "").strip()
    if len(evidence) < MIN_EVIDENCE_CHARS:
        return unstated
    haystack = _norm(_strip_html(job.description or ""))
    if _norm(evidence) not in haystack:
        return unstated  # not a verbatim quote: treat as hallucination
    if _HEDGE_RE.search(evidence):
        return unstated  # preferences ("ideally", "prioritizing") are not eligibility rules

    work_model = (job.work_model or "").lower()
    codes = [c for c in (normalize_country_code(str(x)) for x in raw.get("countries") or []) if c]
    regions = [r for r in (normalize_region_name(str(x)) for x in raw.get("regions") or []) if r]
    excluded = [c for c in (normalize_country_code(str(x)) for x in raw.get("excluded_countries") or []) if c]
    if scope == "worldwide" and work_model in ("hybrid", "in_person", "onsite"):
        return unstated
    if scope == "countries" and not codes:
        return unstated
    if scope == "regions" and not regions:
        return unstated
    return {
        "scope": scope,
        "countries": sorted(set(codes)),
        "regions": list(dict.fromkeys(regions)),
        "excluded": sorted(set(excluded)),
        "open_across_region": bool(raw.get("open_across_region")),
        "evidence": evidence,
    }


def apply_facts(job: JobListing, facts: dict[str, Any], fp: str) -> JobEligibility:
    """Merge a verified (or unstated) result into the job's eligibility without losing other facts."""
    base = job.eligibility or JobEligibility(classification="unknown")
    if facts.get("scope") in (None, "unstated"):
        return base.model_copy(update={"llm_checked_fp": fp, "classification": base.classification or "unknown"})

    update: dict[str, Any] = {
        "source": "llm:gemini",
        "confidence": 0.9,
        "evidence_excerpt": facts["evidence"],
        "llm_checked_fp": fp,
        "llm_verified": True,
    }
    if facts["scope"] == "worldwide":
        update["global_remote_explicit"] = True
    elif facts["scope"] == "countries":
        update["allowed_country_codes"] = facts["countries"]
        update["allowed_residence_countries"] = [country_name_for_code(c) or c for c in facts["countries"]]
        update["residence_restriction_confirmed"] = True
        update["global_remote_explicit"] = False
    else:
        update["allowed_regions"] = facts["regions"]
        update["residence_restriction_confirmed"] = True
        update["pan_regional_remote_confirmed"] = bool(facts.get("open_across_region"))
        update["global_remote_explicit"] = False
    if facts["excluded"]:
        update["excluded_country_codes"] = facts["excluded"]
        update["excluded_residence_countries"] = [country_name_for_code(c) or c for c in facts["excluded"]]

    elig = base.model_copy(update=update)
    elig.classification = _determine_classification(
        global_remote_explicit=elig.global_remote_explicit,
        allowed_codes=elig.allowed_country_codes,
        allowed_regions=elig.allowed_regions,
        work_model=job.work_model,
        physical_country=elig.physical_location_country,
        work_auth=elig.work_authorization_required,
        citizenship=elig.citizenship_requirements,
        clearance=elig.security_clearance_required,
        visa_status=elig.visa_sponsorship_status,
    )
    elig.objective_scope_label = build_objective_scope_label(
        elig, work_model=job.work_model, location=job.location
    )
    ng = evaluate_eligibility_for_country(
        elig, "NG", work_model=job.work_model, location=job.location, provider=job.provider
    )
    elig.nigeria_eligible = True if ng.status == "eligible" else (False if ng.status == "restricted" else None)
    elig.nigeria_eligibility_reason = ng.reason
    return elig


def _extract_text(payload: dict[str, Any]) -> str:
    parts = (((payload.get("candidates") or [{}])[0]).get("content") or {}).get("parts") or []
    return "".join(p.get("text", "") for p in parts if isinstance(p, dict) and not p.get("thought"))


async def classify_batch(
    client: httpx.AsyncClient, items: list[tuple[str, JobListing]]
) -> dict[str, dict[str, Any]]:
    """One Gemini request for up to ``gemini_batch_size`` jobs. Returns raw answers keyed by job id."""
    if not items or not settings.gemini_api_key:
        return {}
    jobs_payload = [{"id": jid, "text": build_slice(job)} for jid, job in items]
    body = {
        "systemInstruction": {"parts": [{"text": SYSTEM_PROMPT}]},
        "contents": [{"role": "user", "parts": [{"text": json.dumps(jobs_payload, ensure_ascii=False)}]}],
        "generationConfig": {
            "temperature": 0.0,
            "maxOutputTokens": 4096,
            "responseMimeType": "application/json",
            "responseSchema": _RESPONSE_SCHEMA,
        },
    }
    resp: httpx.Response | None = None
    for attempt in range(3):  # transient 500/503 spikes are common on free tier
        resp = await client.post(
            GEMINI_ENDPOINT.format(model=settings.gemini_model),
            headers={"x-goog-api-key": settings.gemini_api_key, "content-type": "application/json"},
            json=body,
            timeout=60.0,
        )
        if resp.status_code not in (500, 502, 503, 504):
            break
        await asyncio.sleep(3.0 * (attempt + 1))
    assert resp is not None
    if resp.status_code == 429:
        raise GeminiRateLimited("Gemini free-tier quota reached")
    if resp.status_code >= 400:
        logger.warning(f"[llm-elig] Gemini HTTP {resp.status_code}: {resp.text[:200]}")
        return {}
    try:
        data = json.loads(_extract_text(resp.json()))
    except (ValueError, TypeError) as exc:
        logger.warning(f"[llm-elig] unparseable Gemini response: {exc}")
        return {}
    if isinstance(data, dict):
        data = [data]
    return {str(d["id"]): d for d in data if isinstance(d, dict) and "id" in d}
