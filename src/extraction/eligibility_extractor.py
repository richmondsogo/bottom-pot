"""
Geographic and employment eligibility extraction with strict provenance tracking.

Separates independent dimensions per ADR 0001 (Unknown beats wrong):
  - Work arrangement: onsite | hybrid | remote | unknown
  - Job geography: physical location / country / region
  - Applicant eligibility: worldwide, allowed/excluded ISO-2 countries,
    allowed/excluded regions, work authorization, visa sponsorship, payroll,
    relocation, employment arrangement, timezone, and hybrid attendance.

Evaluates compatibility dynamically for any selectable ISO 3166-1 alpha-2
applicant country without equating remote work with worldwide eligibility or
hard-coding Nigeria as the product boundary.
"""

from __future__ import annotations

import re
from datetime import datetime
from typing import Any

from src.core.countries import (
    ISO2_TO_COUNTRY,
    UNIFORM_CAPABLE_REGIONS,
    normalize_country_code,
    normalize_region_name,
)
from src.core.models import (
    EligibilityClassification,
    EligibilityFact,
    EligibilityFactDimension,
    EmploymentArrangement,
    ExtractionMethod,
    JobEligibility,
    VisaSponsorshipStatus,
)
from src.extraction.eligibility_evaluator import (
    _infer_physical_country_code,
    _normalize_work_arrangement,
    apply_applicant_country_assessment,
    evaluate_eligibility_for_country,
)
from src.extraction.eligibility_labels import (
    build_objective_scope_label,
)
from src.extraction.eligibility_patterns import (
    _CANADIAN_PROVINCE_TOKENS,
    _CITIZENSHIP_RE,
    _CLEARANCE_RE,
    _CONTRACTOR_RE,
    _EMPLOYEE_PAYROLL_RE,
    _EOR_RE,
    _EXCLUDED_RESIDENCE_RE,
    _EXPLICIT_ROLE_GLOBAL_EXEC_RE,
    _GEO_SCOPE,
    _GEO_TOKEN,
    _GLOBAL_NEGATIVE_RE,
    _GLOBAL_REMOTE_RE,
    _HYBRID_ATTENDANCE_RE,
    _LOCAL_MODE_PARENS_RE,
    _LOCAL_MODE_PREFIX_RE,
    _LOCATION_HEADER_LINE_RE,
    _MAJOR_CITY_TO_COUNTRY_CODE,
    _MORE_SUFFIX_RE,
    _NON_COUNTRY_REGIONS,
    _PAN_REGIONAL_REMOTE_RE,
    _PAYROLL_RE,
    _RELOCATION_ASSISTANCE_RE,
    _RELOCATION_REQUIRED_RE,
    _RESIDENCE_PATTERNS,
    _SPONSORSHIP_AVAILABLE_RE,
    _SPONSORSHIP_CONDITIONAL_RE,
    _SPONSORSHIP_UNAVAILABLE_RE,
    _TIMEZONE_RE,
    _US_STATE_CODES,
    _WORK_ANYWHERE_SCOPED_RE,
    _WORK_AUTH_RE,
    NIGERIAN_BOARD_PROVIDERS,
    _is_perks_or_culture_context,
    _is_privacy_or_legal_disclaimer,
    _is_product_marketing_context,
    _strip_eeo_sentences,
    normalize_country_name,
)

__all__ = [
    "NIGERIAN_BOARD_PROVIDERS",
    "_CANADIAN_PROVINCE_TOKENS",
    "_MAJOR_CITY_TO_COUNTRY_CODE",
    "_determine_classification",
    "_infer_physical_country_code",
    "_normalize_work_arrangement",
    "apply_applicant_country_assessment",
    "evaluate_eligibility_for_country",
    "extract_eligibility",
    "normalize_country_name",
]


def _add_fact(
    facts: list[EligibilityFact],
    dimension: EligibilityFactDimension,
    value: str,
    raw_snippet: str,
    method: ExtractionMethod,
    provider_field_name: str | None = None,
) -> None:
    facts.append(
        EligibilityFact(
            dimension=dimension,
            value=value,
            raw_snippet=raw_snippet.strip()[:300],
            method=method,
            provider_field_name=provider_field_name,
        )
    )


def _extract_descriptor(val: Any) -> str | None:
    if isinstance(val, dict):
        desc = val.get("descriptor") or val.get("name") or val.get("alpha2Code")
        return str(desc).strip() if desc else None
    if isinstance(val, str) and val.strip():
        return val.strip()
    return None


def _extract_structured_physical_country(raw_fields: dict[str, Any] | None) -> tuple[str | None, str | None, str | None]:
    """Return (canonical_country, raw_snippet, provider_field_name) from structured fields."""
    if not raw_fields:
        return None, None, None

    for field_name, candidate in (
        ("country", raw_fields.get("country")),
        (
            "jobRequisitionLocation.country",
            (raw_fields.get("jobRequisitionLocation") or {}).get("country")
            if isinstance(raw_fields.get("jobRequisitionLocation"), dict)
            else None,
        ),
    ):
        desc = _extract_descriptor(candidate)
        if desc:
            norm = normalize_country_name(desc)
            if norm and norm not in _NON_COUNTRY_REGIONS:
                return norm, desc, field_name

    # JSON-LD jobLocation.address.addressCountry
    job_loc = raw_fields.get("jobLocation")
    if isinstance(job_loc, list) and job_loc:
        job_loc = job_loc[0]
    if isinstance(job_loc, dict):
        addr = job_loc.get("address")
        if isinstance(addr, dict):
            country_val = addr.get("addressCountry")
            desc = _extract_descriptor(country_val)
            if desc:
                norm = normalize_country_name(desc)
                if norm and norm not in _NON_COUNTRY_REGIONS:
                    return norm, desc, "jobLocation.address.addressCountry"

    # Ashby address.postalAddress.addressCountry
    ashby_addr = raw_fields.get("address")
    if isinstance(ashby_addr, dict):
        postal = ashby_addr.get("postalAddress")
        if isinstance(postal, dict):
            country_val = postal.get("addressCountry")
            desc = _extract_descriptor(country_val)
            if desc:
                norm = normalize_country_name(desc)
                if norm and norm not in _NON_COUNTRY_REGIONS:
                    return norm, desc, "address.postalAddress.addressCountry"

    # Workable location: {"city": ..., "country": "Jordan", "countryCode": "JO", "region": ...}
    wk_loc = raw_fields.get("location")
    if isinstance(wk_loc, dict):
        for k in ("country", "countryCode"):
            desc = _extract_descriptor(wk_loc.get(k))
            if desc:
                norm = normalize_country_name(desc)
                if norm and norm not in _NON_COUNTRY_REGIONS:
                    return norm, desc, f"location.{k}"

    return None, None, None


def _extract_structured_region(raw_fields: dict[str, Any] | None) -> tuple[str | None, str | None, str | None]:
    """Return (canonical_region, raw_snippet, provider_field_name) when structured country is a macro-region."""
    if not raw_fields:
        return None, None, None
    ashby_addr = raw_fields.get("address")
    if isinstance(ashby_addr, dict):
        postal = ashby_addr.get("postalAddress")
        if isinstance(postal, dict):
            desc = _extract_descriptor(postal.get("addressCountry"))
            if desc:
                norm = normalize_country_name(desc)
                if norm in _NON_COUNTRY_REGIONS and norm != "Worldwide":
                    return norm, desc, "address.postalAddress.addressCountry"
    return None, None, None


def _extract_applicant_location_reqs(raw_fields: dict[str, Any] | None) -> tuple[list[str], bool, list[str]]:
    """Extract (countries, global_explicit, raw_snippets) from JSON-LD applicantLocationRequirements."""
    if not raw_fields:
        return [], False, []
    req = raw_fields.get("applicantLocationRequirements")
    if not req:
        return [], False, []

    items = req if isinstance(req, list) else [req]
    countries: list[str] = []
    snippets: list[str] = []
    global_explicit = False

    for item in items:
        raw_name: str | None = None
        if isinstance(item, dict):
            raw_name = _extract_descriptor(item)
        elif isinstance(item, str):
            raw_name = item.strip()
        if not raw_name:
            continue
        norm = normalize_country_name(raw_name)
        if not norm:
            continue
        snippets.append(raw_name)
        if norm == "Worldwide":
            global_explicit = True
        elif norm not in countries:
            countries.append(norm)

    return countries, global_explicit, snippets


def _append_unique(target: list[str] | None, item: str | None) -> list[str] | None:
    if not item:
        return target
    if target is None:
        return [item]
    if item not in target:
        target.append(item)
    return target


def _split_countries_and_regions(labels: list[str] | None) -> tuple[list[str] | None, list[str] | None]:
    """Partition mixed country/region labels into deduped ISO-2 country codes and region labels."""
    if not labels:
        return None, None
    codes: list[str] = []
    regions: list[str] = []
    for item in labels:
        reg = normalize_region_name(item)
        if reg and reg != "Worldwide":
            if reg not in regions:
                regions.append(reg)
            continue
        code = normalize_country_code(item)
        if code and code not in codes:
            codes.append(code)
    return (codes or None), (regions or None)



def _strip_more_suffix(value: str) -> str:
    cleaned = _MORE_SUFFIX_RE.sub("", value.strip())
    cleaned = _LOCAL_MODE_PREFIX_RE.sub("", cleaned)
    cleaned = _LOCAL_MODE_PARENS_RE.sub("", cleaned)
    return cleaned.strip()


def _extract_country_from_location_segment(seg: str) -> str | None:
    """Resolve one city/state/country segment (e.g. 'San Francisco, CA', 'London') to ISO country name."""
    cleaned = _strip_more_suffix(seg)
    if not cleaned:
        return None
    parts = [p.strip() for p in cleaned.split(",") if p.strip()]
    tail = parts[-1] if parts else cleaned
    has_canada = any(
        p.lower() == "canada"
        or p.upper() in _CANADIAN_PROVINCE_TOKENS
        or p.lower() in _CANADIAN_PROVINCE_TOKENS
        for p in parts[:-1]
    )
    if len(parts) >= 2 and tail.upper() in _US_STATE_CODES and not has_canada:
        return "United States"
    c_code = normalize_country_code(tail)
    if not c_code:
        c_code = _MAJOR_CITY_TO_COUNTRY_CODE.get(tail.lower()) or _MAJOR_CITY_TO_COUNTRY_CODE.get(cleaned.lower())
    return ISO2_TO_COUNTRY[c_code] if c_code else None


def _collect_multihub_countries(
    location: str | None,
    raw_fields: dict[str, Any] | None,
) -> tuple[list[str], str]:
    """Collect distinct country names across Teamtailor/Personio all_locations, Workable locations, or [;|] segments."""
    if isinstance(raw_fields, dict):
        all_locs = raw_fields.get("all_locations")
        if isinstance(all_locs, list) and all_locs:
            from_all: list[str] = []
            for seg in all_locs:
                if isinstance(seg, str):
                    c_name = _extract_country_from_location_segment(seg)
                    if c_name and c_name not in from_all:
                        from_all.append(c_name)
            if len(from_all) >= 2:
                return from_all, "all_locations"

        wk_locs = raw_fields.get("locations")
        if isinstance(wk_locs, list) and wk_locs:
            from_wk: list[str] = []
            for entry in wk_locs:
                c_name: str | None = None
                if isinstance(entry, dict):
                    raw_c = _extract_descriptor(entry.get("countryCode")) or _extract_descriptor(entry.get("country"))
                    if raw_c:
                        c_code = normalize_country_code(raw_c)
                        c_name = ISO2_TO_COUNTRY[c_code] if c_code else None
                elif isinstance(entry, str):
                    c_name = _extract_country_from_location_segment(entry)
                if c_name and c_name not in from_wk:
                    from_wk.append(c_name)
            if len(from_wk) >= 2:
                return from_wk, "locations"

    if location and (";" in location or "|" in location):
        from_loc: list[str] = []
        for seg in re.split(r"[;|]", location):
            c_name = _extract_country_from_location_segment(seg)
            if c_name and c_name not in from_loc:
                from_loc.append(c_name)
        if len(from_loc) >= 2:
            return from_loc, "location"

    return [], "location"


def _extract_remote_entry_geo(raw_entry: str) -> str | None:
    """Resolve one cleaned remote location entry strictly to a canonical country or non-Worldwide macro-region."""
    cleaned = re.sub(r"\(\s*(?:remote|home[- ]?based)\s*\)", "", raw_entry, flags=re.IGNORECASE)
    cleaned = re.sub(r"^\s*(?:remote|home[- ]?based)\s*[-–,:]?\s*", "", cleaned, flags=re.IGNORECASE)
    cleaned = cleaned.strip(" ,.;:-–/()")
    if not cleaned:
        return None
    reg = normalize_region_name(cleaned)
    if reg and reg != "Worldwide":
        return reg
    code = normalize_country_code(cleaned)
    return ISO2_TO_COUNTRY[code] if code else None


def _collect_remote_structured_geos(
    location: str | None,
    raw_fields: dict[str, Any] | None,
) -> tuple[list[str], str]:
    """Resolve Ashby multi-country remote secondaryLocations (or delimited country lists) conservatively."""
    sec_locs = raw_fields.get("secondaryLocations") if isinstance(raw_fields, dict) else None
    has_secondary = isinstance(sec_locs, list) and len(sec_locs) > 0
    if not has_secondary:
        return [], "location"

    raw_entries: list[str] = []
    primary = raw_fields.get("location") or raw_fields.get("locationName") or location
    if isinstance(primary, str) and primary.strip():
        raw_entries.extend(seg.strip() for seg in re.split(r"[;|]", primary) if seg.strip())

    for item in sec_locs:
        loc_str: str | None = None
        if isinstance(item, dict):
            loc_str = item.get("location") or item.get("locationName")
            if not loc_str and isinstance(item.get("address"), dict):
                postal = item["address"].get("postalAddress")
                if isinstance(postal, dict):
                    loc_str = _extract_descriptor(postal.get("addressCountry"))
        elif isinstance(item, str):
            loc_str = item
        if isinstance(loc_str, str) and loc_str.strip():
            raw_entries.append(loc_str.strip())

    # Require every meaningful token in the multi-location list to resolve strictly as a country or region
    # (never trigger on city/office names or bare single-country HQ).
    resolved: list[str] = []
    meaningful = 0
    for entry in raw_entries:
        if entry.strip().lower() in {"remote", "home-based", "home based"}:
            continue
        meaningful += 1
        geo = _extract_remote_entry_geo(entry)
        if not geo:
            return [], "secondaryLocations"
        if geo not in resolved:
            resolved.append(geo)
    if meaningful >= 2 and resolved:
        return resolved, "secondaryLocations"
    return [], "secondaryLocations"



def _determine_classification(
    *,
    global_remote_explicit: bool | None,
    allowed_codes: list[str] | None,
    allowed_regions: list[str] | None,
    work_model: str | None,
    physical_country: str | None,
    work_auth: list[str] | None,
    citizenship: list[str] | None,
    clearance: str | None,
    visa_status: VisaSponsorshipStatus | None,
) -> EligibilityClassification:
    work_arrangement = _normalize_work_arrangement(work_model)
    if global_remote_explicit and not allowed_codes and not allowed_regions:
        return "worldwide"
    if allowed_codes:
        return "country_restricted"
    if allowed_regions:
        return "region_restricted"
    if work_arrangement in ("onsite", "hybrid") and physical_country:
        return "onsite_or_hybrid_local"
    if work_auth or citizenship or clearance or visa_status == "not_available":
        return "work_auth_disclosed"
    return "unknown"


def extract_eligibility(
    *,
    provider: str,
    raw_workplace_type: str | None = None,
    work_model: str | None = None,
    location: str | None = None,
    raw_location: str | None = None,
    description: str | None = None,
    raw_fields: dict[str, Any] | None = None,
    description_is_authentic: bool = True,
    method: ExtractionMethod = ExtractionMethod.ATS_API,
    evidence_url: str | None = None,
    verified_at: datetime | None = None,
) -> JobEligibility | None:
    """
    Extract conservative geographic and employment eligibility facts without
    assuming a fixed applicant country, then populate backward-compatible fields.
    """
    has_structured_fields = bool(
        raw_fields
        and (
            raw_fields.get("applicantLocationRequirements")
            or raw_fields.get("country")
            or raw_fields.get("jobRequisitionLocation")
            or raw_fields.get("jobLocation")
            or raw_fields.get("address")
        )
    )

    if (not description_is_authentic or method == ExtractionMethod.SNIPPET) and not has_structured_fields:
        return None

    facts: list[EligibilityFact] = []
    physical_country, physical_snip, physical_field = _extract_structured_physical_country(raw_fields)
    if physical_country and physical_snip:
        _add_fact(
            facts,
            "physical_location",
            physical_country,
            physical_snip,
            method,
            physical_field,
        )
    elif location:
        first_loc = re.split(r"[;|]", location)[0].strip()
        resolved_phys = _extract_country_from_location_segment(first_loc)
        if resolved_phys:
            physical_country = resolved_phys
            _add_fact(facts, "physical_location", physical_country, location, method, "location")

    req_countries, req_global, req_snips = _extract_applicant_location_reqs(raw_fields)
    allowed_residence: list[str] | None = req_countries if req_countries else None
    excluded_residence: list[str] | None = None
    residence_confirmed: bool | None = True if req_countries else None
    global_remote_explicit: bool | None = None
    pan_regional_remote_confirmed: bool | None = None

    # Check Lever-style commitment remote scope tags (e.g. "Remote - Latam", "Remote - US")
    cats = (raw_fields or {}).get("categories") if isinstance(raw_fields, dict) else None
    commitment_val = cats.get("commitment") if isinstance(cats, dict) else None
    if isinstance(commitment_val, str) and commitment_val.strip():
        comm_m = re.match(
            rf"^\s*remote\s*[-–/(:]\s*(?P<geo>{_GEO_SCOPE})\s*\)?\s*$",
            commitment_val.strip(),
            re.IGNORECASE,
        )
        if comm_m:
            for geo_hit in re.finditer(_GEO_TOKEN, comm_m.group("geo"), re.IGNORECASE):
                norm_comm_geo = normalize_country_name(geo_hit.group(0))
                if norm_comm_geo and norm_comm_geo != "Worldwide":
                    allowed_residence = _append_unique(allowed_residence, norm_comm_geo)
                    residence_confirmed = True
                    _add_fact(
                        facts,
                        "allowed_residence",
                        norm_comm_geo,
                        commitment_val.strip(),
                        method,
                        "categories.commitment",
                    )

    # Multi-hub hybrid/onsite location strings and structured arrays
    norm_wm = _normalize_work_arrangement(work_model)
    if norm_wm in ("hybrid", "onsite") and not allowed_residence:
        hub_countries, hub_field = _collect_multihub_countries(location, raw_fields)
        if len(hub_countries) >= 2:
            for c_name in hub_countries:
                allowed_residence = _append_unique(allowed_residence, c_name)
                residence_confirmed = True
                _add_fact(facts, "allowed_residence", c_name, location or ", ".join(hub_countries), method, hub_field)

    explicit_role_global_exec = bool(
        description
        and description_is_authentic
        and method != ExtractionMethod.SNIPPET
        and _EXPLICIT_ROLE_GLOBAL_EXEC_RE.search(description)
    )

    if location and not allowed_residence and not explicit_role_global_exec:
        loc_clean = re.sub(r"[\(\[\)\]]", " ", location)
        has_remote_loc_marker = bool(re.search(r"\b(?:remote|home[- ]?based)\b", loc_clean, re.IGNORECASE))
        if has_remote_loc_marker:
            found_loc_geos: list[str] = []
            for geo_hit in re.finditer(_GEO_TOKEN, loc_clean, re.IGNORECASE):
                norm_geo = normalize_country_name(geo_hit.group(0))
                if norm_geo and norm_geo != "Worldwide" and norm_geo not in found_loc_geos:
                    found_loc_geos.append(norm_geo)
            # Also resolve exact delimited segments not explicitly in _GEO_TOKEN (e.g. Slovakia (Remote))
            if ";" in location or "|" in location:
                for seg in re.split(r"[;|]", location):
                    seg_geo = _extract_remote_entry_geo(seg)
                    if seg_geo and seg_geo not in found_loc_geos:
                        found_loc_geos.append(seg_geo)
            for norm_geo in found_loc_geos:
                allowed_residence = _append_unique(allowed_residence, norm_geo)
                residence_confirmed = True
                if normalize_region_name(norm_geo) in UNIFORM_CAPABLE_REGIONS:
                    pan_regional_remote_confirmed = True
                _add_fact(facts, "allowed_residence", norm_geo, location, method, "location")
        elif work_model == "remote":
            # Bare compound multi-region location on explicit remote role (e.g. "NAMER and LatAm")
            region_tokens = [
                tok.strip()
                for tok in re.split(r"\s*(?:,|;|/|&|\band\b|\bor\b)\s*", loc_clean, flags=re.IGNORECASE)
                if tok.strip()
            ]
            if len(region_tokens) >= 2:
                resolved_regs = [normalize_region_name(tok) for tok in region_tokens]
                if all(r and r != "Worldwide" for r in resolved_regs):
                    for reg_name in resolved_regs:
                        if reg_name:
                            allowed_residence = _append_unique(allowed_residence, reg_name)
                            residence_confirmed = True
                            _add_fact(facts, "allowed_residence", reg_name, location, method, "location")

    for c, snip in zip(req_countries, req_snips):
        _add_fact(
            facts,
            "allowed_residence",
            c,
            snip,
            ExtractionMethod.JSON_LD,
            "applicantLocationRequirements",
        )
    if req_global and not allowed_residence:
        global_remote_explicit = True
        _add_fact(
            facts,
            "global_remote",
            "Worldwide",
            ", ".join(req_snips) or "Worldwide",
            ExtractionMethod.JSON_LD,
            "applicantLocationRequirements",
        )

    citizenship: list[str] | None = None
    clearance: str | None = None
    work_auth: list[str] | None = None
    visa_status: VisaSponsorshipStatus | None = None
    payroll_reqs: list[str] | None = None
    relocation_required: bool | None = None
    relocation_assistance: bool | None = None
    arrangement: EmploymentArrangement | None = None
    timezone_req: str | None = None
    hybrid_attendance_confirmed = False
    cleaned_desc: str | None = None
    scoped_matches: list[re.Match[str]] = []

    if description and description_is_authentic and method != ExtractionMethod.SNIPPET:
        cleaned_desc = _strip_eeo_sentences(description)
        text_method = method

        # 1. Extract explicit scoped residence & restriction facts BEFORE checking global worldwide claims
        scoped_matches = list(_WORK_ANYWHERE_SCOPED_RE.finditer(cleaned_desc))
        for sm in scoped_matches:
            scope_text = sm.group("scope")
            for geo_hit in re.finditer(_GEO_TOKEN, scope_text, re.IGNORECASE):
                norm_geo = normalize_country_name(geo_hit.group(0))
                if norm_geo and norm_geo != "Worldwide":
                    allowed_residence = _append_unique(allowed_residence, norm_geo)
                    residence_confirmed = True
                    _add_fact(facts, "allowed_residence", norm_geo, sm.group(0), text_method, "description")

        for pat in _RESIDENCE_PATTERNS:
            for m in pat.finditer(cleaned_desc):
                for geo_hit in re.finditer(_GEO_TOKEN, m.group("geo"), re.IGNORECASE):
                    norm_geo = normalize_country_name(geo_hit.group(0))
                    if norm_geo and norm_geo != "Worldwide":
                        allowed_residence = _append_unique(allowed_residence, norm_geo)
                        residence_confirmed = True
                        _add_fact(facts, "allowed_residence", norm_geo, m.group(0), text_method, "description")

        # Multi-country explicit "Location: City, Country or City, Country" lines in description
        for loc_m in _LOCATION_HEADER_LINE_RE.finditer(cleaned_desc):
            line_val = loc_m.group("line")
            line_geos: list[str] = []
            for geo_hit in re.finditer(_GEO_TOKEN, line_val, re.IGNORECASE):
                norm_geo = normalize_country_name(geo_hit.group(0))
                if norm_geo and norm_geo != "Worldwide" and norm_geo not in line_geos:
                    line_geos.append(norm_geo)
            if len(line_geos) >= 2:
                for norm_geo in line_geos:
                    allowed_residence = _append_unique(allowed_residence, norm_geo)
                    residence_confirmed = True
                    _add_fact(facts, "allowed_residence", norm_geo, loc_m.group(0), text_method, "description")

        if _PAN_REGIONAL_REMOTE_RE.search(cleaned_desc) and work_model == "remote":
            pan_regional_remote_confirmed = True

        for m in _EXCLUDED_RESIDENCE_RE.finditer(cleaned_desc):
            for geo_hit in re.finditer(_GEO_TOKEN, m.group("geo"), re.IGNORECASE):
                norm_geo = normalize_country_name(geo_hit.group(0))
                if norm_geo and norm_geo != "Worldwide":
                    excluded_residence = _append_unique(excluded_residence, norm_geo)
                    _add_fact(facts, "excluded_residence", norm_geo, m.group(0), text_method, "description")

        for m in _CITIZENSHIP_RE.finditer(cleaned_desc):
            raw_geo = m.group("geo") or m.group("geo2")
            norm_geo = normalize_country_name(raw_geo)
            if norm_geo:
                citizenship = _append_unique(citizenship, norm_geo)
                _add_fact(facts, "citizenship", norm_geo, m.group(0), text_method, "description")

        if m_clr := _CLEARANCE_RE.search(cleaned_desc):
            clearance = m_clr.group(0).strip()
            _add_fact(facts, "security_clearance", clearance, m_clr.group(0), text_method, "description")

        for m in _WORK_AUTH_RE.finditer(cleaned_desc):
            raw_geo = m.group("geo") or m.group("geo2") or m.group("geo3")
            norm_geo = normalize_country_name(raw_geo)
            if norm_geo:
                work_auth = _append_unique(work_auth, norm_geo)
                _add_fact(facts, "work_authorization", norm_geo, m.group(0), text_method, "description")

        if m_unavail := _SPONSORSHIP_UNAVAILABLE_RE.search(cleaned_desc):
            visa_status = "not_available"
            _add_fact(facts, "visa_sponsorship", "not_available", m_unavail.group(0), text_method, "description")
        elif m_cond := _SPONSORSHIP_CONDITIONAL_RE.search(cleaned_desc):
            visa_status = "conditional"
            _add_fact(facts, "visa_sponsorship", "conditional", m_cond.group(0), text_method, "description")
        elif m_avail := _SPONSORSHIP_AVAILABLE_RE.search(cleaned_desc):
            visa_status = "available"
            _add_fact(facts, "visa_sponsorship", "available", m_avail.group(0), text_method, "description")

        for m in _PAYROLL_RE.finditer(cleaned_desc):
            norm_geo = normalize_country_name(m.group("geo"))
            if norm_geo:
                payroll_reqs = _append_unique(payroll_reqs, norm_geo)
                _add_fact(facts, "payroll_requirement", norm_geo, m.group(0), text_method, "description")

        if m_rel_req := _RELOCATION_REQUIRED_RE.search(cleaned_desc):
            relocation_required = True
            _add_fact(facts, "relocation_required", "true", m_rel_req.group(0), text_method, "description")
        if m_rel_ast := _RELOCATION_ASSISTANCE_RE.search(cleaned_desc):
            relocation_assistance = True
            _add_fact(facts, "relocation_assistance", "true", m_rel_ast.group(0), text_method, "description")

        # Distinguish EOR before generic contractor/employee
        if m_eor := _EOR_RE.search(cleaned_desc):
            arrangement = "eor"
            _add_fact(facts, "employment_arrangement", "eor", m_eor.group(0), text_method, "description")
        else:
            for m_ctr in _CONTRACTOR_RE.finditer(cleaned_desc):
                if not _is_privacy_or_legal_disclaimer(cleaned_desc, m_ctr.start()):
                    arrangement = "contractor"
                    _add_fact(facts, "employment_arrangement", "contractor", m_ctr.group(0), text_method, "description")
                    break
        if not arrangement:
            if m_emp := _EMPLOYEE_PAYROLL_RE.search(cleaned_desc):
                arrangement = "employee"
                _add_fact(facts, "employment_arrangement", "employee", m_emp.group(0), text_method, "description")

        if m_tz := _TIMEZONE_RE.search(cleaned_desc):
            timezone_req = m_tz.group(0).strip()
            _add_fact(facts, "timezone", timezone_req, m_tz.group(0), text_method, "description")

        if work_model == "hybrid":
            if m_hyb := _HYBRID_ATTENDANCE_RE.search(cleaned_desc):
                hybrid_attendance_confirmed = True
                _add_fact(facts, "hybrid_attendance", "required", m_hyb.group(0), text_method, "description")

    # Structured multi-country remote lists (Ashby secondaryLocations) after prose residence patterns
    if work_model == "remote" and not allowed_residence and not explicit_role_global_exec:
        sec_geos, sec_field = _collect_remote_structured_geos(location, raw_fields)
        for geo_name in sec_geos:
            allowed_residence = _append_unique(allowed_residence, geo_name)
            residence_confirmed = True
            if normalize_region_name(geo_name) in UNIFORM_CAPABLE_REGIONS:
                pan_regional_remote_confirmed = True
            _add_fact(facts, "allowed_residence", geo_name, location or ", ".join(sec_geos), method, sec_field)

    # 2. Only consider explicit global_remote if NO country/region residence, payroll, or physical city/hybrid lock exists
    if cleaned_desc is not None:
        phys_without_remote_marker = bool(
            physical_country
            and not re.search(r"\b(?:remote|global|worldwide|anywhere)\b", location or "", re.IGNORECASE)
        )
        if (
            norm_wm not in ("onsite", "hybrid")
            and (not phys_without_remote_marker or (norm_wm == "remote" and explicit_role_global_exec))
            and not _GLOBAL_NEGATIVE_RE.search(cleaned_desc)
            and not residence_confirmed
            and not allowed_residence
            and not payroll_reqs
            and not global_remote_explicit
        ):
            for m_glob in _GLOBAL_REMOTE_RE.finditer(cleaned_desc):
                if any(sm.start() <= m_glob.start() < sm.end() for sm in scoped_matches):
                    continue
                if _is_perks_or_culture_context(cleaned_desc, m_glob.start()):
                    continue
                is_role_exec = explicit_role_global_exec and m_glob.group(0).lower().startswith("can be executed")
                if _is_product_marketing_context(cleaned_desc, m_glob.start()) and not is_role_exec:
                    continue
                tail = cleaned_desc[m_glob.end():m_glob.end() + 55]
                if re.match(
                    rf"\s*(?:(?:in|within|across)\s+(?:the\s+)?(?:{_GEO_TOKEN})\b|between\s+|on\s+(?:the\s+)?(?:east|west)\s+coast\b)",
                    tail,
                    re.IGNORECASE,
                ):
                    continue
                global_remote_explicit = True
                _add_fact(facts, "global_remote", "Worldwide", m_glob.group(0), method, "description")
                break

    # Treat non-country regional structured address values (e.g. "European Union") as regional residence
    # evidence on remote roles when no residence constraint was already captured, never as physical_country.
    if work_model == "remote" and not allowed_residence and not explicit_role_global_exec:
        reg_val, reg_snip, reg_field = _extract_structured_region(raw_fields)
        if reg_val and reg_snip:
            allowed_residence = _append_unique(allowed_residence, reg_val)
            residence_confirmed = True
            global_remote_explicit = None
            _add_fact(facts, "allowed_residence", reg_val, reg_snip, method, reg_field)

    # Also treat non-country regional location labels (e.g. "EMEA", "Africa", "Remote, AMER") on remote roles conservatively
    if work_model == "remote" and not allowed_residence and not explicit_role_global_exec and location:
        stripped_loc = re.sub(r"\b(?:remote|home[- ]?based)\b", "", location, flags=re.IGNORECASE).strip(" ,.;:-–/()")
        loc_reg = normalize_region_name(location) or normalize_region_name(stripped_loc)
        if loc_reg and loc_reg != "Worldwide":
            allowed_residence = _append_unique(allowed_residence, loc_reg)
            residence_confirmed = True
            global_remote_explicit = None
            _add_fact(facts, "allowed_residence", loc_reg, location, method, "location")

    # If a location string explicitly says "Worldwide" / "Global" / "Anywhere" with remote work and no restrictions, capture it
    if (
        work_model == "remote"
        and not allowed_residence
        and not residence_confirmed
        and not global_remote_explicit
        and not payroll_reqs
        and location
    ):
        first_loc_seg = re.split(r"[;|]", location)[0].strip()
        stripped_loc = re.sub(r"\b(?:remote|home[- ]?based)\b", "", location, flags=re.IGNORECASE).strip(" ,.;:-–/()")
        stripped_first = re.sub(r"\b(?:remote|home[- ]?based)\b", "", first_loc_seg, flags=re.IGNORECASE).strip(" ,.;:-–/()")
        if (
            normalize_region_name(location) == "Worldwide"
            or normalize_region_name(stripped_loc) == "Worldwide"
            or normalize_region_name(first_loc_seg) == "Worldwide"
            or normalize_region_name(stripped_first) == "Worldwide"
        ):
            global_remote_explicit = True
            _add_fact(facts, "global_remote", "Worldwide", location, method, "location")

    # A single specific city with no work model and no mention of remote anywhere is an on-site role:
    # only people in that country are eligible (a remote exception would still include them).
    if (
        not work_model
        and physical_country
        and location
        and not allowed_residence
        and not residence_confirmed
        and not global_remote_explicit
        and not excluded_residence
        and not payroll_reqs
        and not re.search(r"[;|]|\bor\b|/", location, flags=re.IGNORECASE)
        and not normalize_country_code(location)
        and not normalize_region_name(location)
        and description
        and description.strip()
        and not re.search(
            r"\b(remote|remotely|work(?:ing)? from home|wfh|anywhere|distributed|telecommut\w*|virtual(?:ly)?)\b",
            f"{location} {description}",
            flags=re.IGNORECASE,
        )
    ):
        allowed_residence = [physical_country]
        residence_confirmed = True
        _add_fact(facts, "allowed_residence", physical_country, location, method, "location")

    allowed_codes, allowed_regions = _split_countries_and_regions(allowed_residence)
    excluded_codes, excluded_regions = _split_countries_and_regions(excluded_residence)
    physical_country_code = normalize_country_code(physical_country) if physical_country else None

    classification = _determine_classification(
        global_remote_explicit=global_remote_explicit,
        allowed_codes=allowed_codes,
        allowed_regions=allowed_regions,
        work_model=work_model,
        physical_country=physical_country,
        work_auth=work_auth,
        citizenship=citizenship,
        clearance=clearance,
        visa_status=visa_status,
    )

    evidence_excerpt: str | None = None
    source_name: str | None = None
    if facts:
        primary_fact = next(
            (
                f for f in facts
                if f.dimension in (
                    "allowed_residence",
                    "excluded_residence",
                    "global_remote",
                    "payroll_requirement",
                    "hybrid_attendance",
                    "relocation_required",
                )
            ),
            facts[0],
        )
        evidence_excerpt = primary_fact.raw_snippet
        source_name = primary_fact.provider_field_name or primary_fact.method.value
    elif work_model in ("in_person", "onsite") and physical_country:
        source_name = physical_field or "location"

    has_any_signal = any([
        facts,
        physical_country,
        allowed_residence,
        excluded_residence,
        global_remote_explicit,
        citizenship,
        clearance,
        work_auth,
        visa_status,
        payroll_reqs,
        relocation_required is not None,
        relocation_assistance is not None,
        arrangement,
        timezone_req,
        hybrid_attendance_confirmed,
    ])
    desc_text = description or ""
    us_benefits_clues = bool(
        re.search(
            r"\b(?:401\s*\(?k\)?|W-?2\s+(?:employee|role|position|only|payroll)|"
            r"medical,?\s+dental,?\s+(?:and\s+)?vision|california\s+(?:consumer\s+privacy|pay\s+transparency)|"
            r"colorado\s+equal\s+pay|new\s+york\s+(?:city\s+)?salary\s+range|"
            r"e-?verify|i-?9\s+verification|hsa\s*/?\s*fsa|pto\s+and\s+401k)\b",
            desc_text,
            re.IGNORECASE,
        )
    ) if desc_text else False
    global_friendly_clues = bool(
        re.search(
            r"\b(?:distributed\s+(?:team|company|workforce)|async[\s-]*first|"
            r"employer\s+of\s+record|\bEOR\b|\bdeel\b|remote\.com|oyster\s+hr|"
            r"global\s+(?:remote\s+)?team|international\s+contractors?|"
            r"hire\s+(?:globally|worldwide|internationally))\b",
            desc_text,
            re.IGNORECASE,
        )
    ) if desc_text else False
    local_currency_code: str | None = None
    if isinstance(raw_fields, dict):
        for cur_key in ("currency", "currencyCode", "salary_currency_iso_code"):
            raw_cur = raw_fields.get(cur_key)
            if isinstance(raw_cur, str) and len(raw_cur.strip()) == 3:
                local_currency_code = raw_cur.strip().upper()
                break
    if not local_currency_code and desc_text:
        if re.search(r"\bGBP\b|£\s?\d{2,3}[,\d]*", desc_text):
            local_currency_code = "GBP"
        elif re.search(r"\bCAD\b|CA\$\s?\d{2,3}", desc_text):
            local_currency_code = "CAD"
        elif re.search(r"\bAUD\b|AU\$\s?\d{2,3}", desc_text):
            local_currency_code = "AUD"
        elif re.search(r"\bNGN\b|₦\s?\d", desc_text):
            local_currency_code = "NGN"
        elif re.search(r"\bINR\b|₹\s?\d", desc_text):
            local_currency_code = "INR"
        elif re.search(r"\bZAR\b", desc_text):
            local_currency_code = "ZAR"
    if not has_any_signal and not (desc_text.strip()):
        return None

    elig = JobEligibility(
        classification=classification,
        physical_location_country=physical_country,
        physical_location_country_code=physical_country_code,
        allowed_residence_countries=allowed_residence,
        allowed_country_codes=allowed_codes,
        excluded_residence_countries=excluded_residence,
        excluded_country_codes=excluded_codes,
        allowed_regions=allowed_regions,
        excluded_regions=excluded_regions,
        residence_restriction_confirmed=residence_confirmed,
        global_remote_explicit=global_remote_explicit,
        pan_regional_remote_confirmed=pan_regional_remote_confirmed,
        hybrid_attendance_confirmed=True if hybrid_attendance_confirmed else None,
        citizenship_requirements=citizenship,
        security_clearance_required=clearance,
        work_authorization_required=work_auth,
        visa_sponsorship_status=visa_status,
        payroll_requirements=payroll_reqs,
        relocation_required=relocation_required,
        relocation_assistance=relocation_assistance,
        employment_arrangement=arrangement,
        timezone_requirements=timezone_req,
        evidence_url=evidence_url,
        evidence_excerpt=evidence_excerpt,
        source=source_name,
        verified_at=verified_at,
        us_benefits_clues=True if us_benefits_clues else None,
        global_friendly_clues=True if global_friendly_clues else None,
        local_currency_code=local_currency_code,
        facts=facts,
    )
    elig.objective_scope_label = build_objective_scope_label(
        elig,
        work_model=work_model,
        location=location,
    )

    # Derive backward-compatible Nigeria evaluation via the shared global country evaluator
    ng_assessment = evaluate_eligibility_for_country(
        elig,
        "NG",
        work_model=work_model,
        location=location,
        provider=provider,
    )
    elig.nigeria_eligible = (
        True
        if ng_assessment.status == "eligible"
        else (False if ng_assessment.status == "restricted" else None)
    )
    elig.nigeria_eligibility_reason = ng_assessment.reason
    return elig
