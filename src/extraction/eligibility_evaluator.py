"""Country-specific applicant eligibility evaluation against extracted JobEligibility."""

from __future__ import annotations

import re

from src.core.countries import (
    ISO2_TO_COUNTRY,
    UNIFORM_CAPABLE_REGIONS,
    country_name_for_code,
    is_country_in_region,
    normalize_country_code,
)
from src.core.models import (
    ApplicantEligibilityAssessment,
    EligibilityStatus,
    JobEligibility,
    JobListing,
    WorkArrangement,
)
from src.extraction.eligibility_labels import _build_summary_label
from src.extraction.eligibility_patterns import (
    _NG_BOARD_ELIGIBLE_REASON,
    NIGERIAN_BOARD_PROVIDERS,
)


def _split_countries_and_regions(
    labels: list[str] | None,
) -> tuple[list[str] | None, list[str] | None]:
    from src.extraction.eligibility_extractor import _split_countries_and_regions as _impl

    return _impl(labels)


def _extract_country_from_location_segment(seg: str) -> str | None:
    from src.extraction.eligibility_extractor import _extract_country_from_location_segment as _impl

    return _impl(seg)


def _normalize_work_arrangement(work_model: str | None) -> WorkArrangement:
    wm = (work_model or "").strip().lower().replace("-", "_").replace(" ", "_")
    if wm == "remote":
        return "remote"
    if wm == "hybrid":
        return "hybrid"
    if wm in ("in_person", "onsite", "on_site"):
        return "onsite"
    return "unknown"



def _infer_physical_country_code(eligibility: JobEligibility, location: str | None) -> str | None:
    if eligibility.physical_location_country_code:
        norm = normalize_country_code(eligibility.physical_location_country_code)
        if norm:
            return norm
    if eligibility.physical_location_country:
        norm = normalize_country_code(eligibility.physical_location_country)
        if norm:
            return norm
    if location:
        first_loc = re.split(r"[;|]", location)[0].strip()
        country_name = _extract_country_from_location_segment(first_loc)
        if country_name:
            return normalize_country_code(country_name)
    return None


def evaluate_eligibility_for_country(
    eligibility: JobEligibility | None,
    applicant_country: str,
    *,
    work_model: str | None = None,
    location: str | None = None,
    provider: str | None = None,
) -> ApplicantEligibilityAssessment:
    """
    Evaluate job compatibility for a specific ISO 3166-1 alpha-2 applicant country.

    Preserves conservative ADR 0001 semantics:
    - Never converts missing eligibility metadata or generic 'remote' into worldwide.
    - Never assumes broad business regions (EMEA, Europe, APAC, LATAM) confer uniform
      eligibility across all member countries.
    - Gives explicit country/payroll/attendance restrictions precedence over generic claims.
    """
    cc = normalize_country_code(applicant_country)
    if not cc:
        raise ValueError(f"Unsupported applicant country code: {applicant_country!r}")
    country_name = ISO2_TO_COUNTRY[cc]
    work_arrangement = _normalize_work_arrangement(work_model)
    is_ng_board = cc == "NG" and (provider or "").strip().lower() in NIGERIAN_BOARD_PROVIDERS

    if eligibility is None:
        if is_ng_board:
            summary = _build_summary_label(
                work_arrangement=work_arrangement,
                status="eligible",
                applicant_country_name=country_name,
                applicant_country_code=cc,
                global_remote_explicit=None,
                allowed_codes=[],
                allowed_regions=[],
                excluded_codes=[],
                excluded_regions=[],
                location=location,
                physical_country_name=None,
            )
            return ApplicantEligibilityAssessment(
                applicant_country_code=cc,
                applicant_country_name=country_name,
                status="eligible",
                reason=_NG_BOARD_ELIGIBLE_REASON,
                work_arrangement=work_arrangement,
                summary_label=summary,
            )
        summary = (
            "Remote · Eligibility unverified"
            if work_arrangement == "remote"
            else (
                f"{work_arrangement.capitalize()} · {location.strip()}"
                if work_arrangement in ("onsite", "hybrid") and location and location.strip()
                else None
            )
        )
        return ApplicantEligibilityAssessment(
            applicant_country_code=cc,
            applicant_country_name=country_name,
            status="unknown",
            reason=None,
            work_arrangement=work_arrangement,
            summary_label=summary,
        )

    allowed_codes = list(eligibility.allowed_country_codes or [])
    allowed_regions = list(eligibility.allowed_regions or [])
    if not allowed_codes and not allowed_regions and eligibility.allowed_residence_countries:
        fb_codes, fb_regs = _split_countries_and_regions(eligibility.allowed_residence_countries)
        allowed_codes = fb_codes or []
        allowed_regions = fb_regs or []

    excluded_codes = list(eligibility.excluded_country_codes or [])
    excluded_regions = list(eligibility.excluded_regions or [])
    if not excluded_codes and not excluded_regions and eligibility.excluded_residence_countries:
        ex_codes, ex_regs = _split_countries_and_regions(eligibility.excluded_residence_countries)
        excluded_codes = ex_codes or []
        excluded_regions = ex_regs or []

    phys_code = _infer_physical_country_code(eligibility, location)
    phys_name = eligibility.physical_location_country or (country_name_for_code(phys_code) if phys_code else None)

    payroll_codes, payroll_regs = _split_countries_and_regions(eligibility.payroll_requirements)
    payroll_codes = payroll_codes or []
    payroll_regs = payroll_regs or []

    work_auth_codes, _ = _split_countries_and_regions(eligibility.work_authorization_required)
    work_auth_codes = work_auth_codes or []
    citizenship_codes, _ = _split_countries_and_regions(eligibility.citizenship_requirements)
    citizenship_codes = citizenship_codes or []

    hybrid_confirmed = eligibility.hybrid_attendance_confirmed
    if hybrid_confirmed is None:
        hybrid_confirmed = any(f.dimension == "hybrid_attendance" for f in (eligibility.facts or []))

    foreign_physical = bool(phys_code and phys_code != cc)
    in_allowed_code = cc in allowed_codes
    in_allowed_region = any(is_country_in_region(cc, reg) for reg in allowed_regions)
    has_residence_scope = bool(
        eligibility.residence_restriction_confirmed or allowed_codes or allowed_regions
    )
    has_foreign_payroll = bool(
        (payroll_codes or payroll_regs)
        and cc not in payroll_codes
        and not any(is_country_in_region(cc, reg) for reg in payroll_regs)
    )

    def _make_result(status: EligibilityStatus, reason: str | None) -> ApplicantEligibilityAssessment:
        eff_codes = allowed_codes if not (is_ng_board and status == "eligible" and cc not in allowed_codes) else []
        eff_regs = (
            [r for r in allowed_regions if is_country_in_region(cc, r)]
            if (is_ng_board and status == "eligible")
            else allowed_regions
        )
        summary = _build_summary_label(
            work_arrangement=work_arrangement,
            status=status,
            applicant_country_name=country_name,
            applicant_country_code=cc,
            global_remote_explicit=eligibility.global_remote_explicit,
            allowed_codes=eff_codes,
            allowed_regions=eff_regs,
            excluded_codes=excluded_codes,
            excluded_regions=excluded_regions,
            location=location,
            physical_country_name=phys_name,
        )
        return ApplicantEligibilityAssessment(
            applicant_country_code=cc,
            applicant_country_name=country_name,
            status=status,
            reason=reason,
            work_arrangement=work_arrangement,
            summary_label=summary,
        )

    # 1. Explicit country exclusion
    if cc in excluded_codes:
        return _make_result("restricted", f"Role explicitly excludes applicants residing in {country_name}.")

    # 2. Explicit regional exclusion
    matching_excl_reg = next((r for r in excluded_regions if is_country_in_region(cc, r)), None)
    if matching_excl_reg:
        return _make_result("restricted", f"Role explicitly excludes applicants in {matching_excl_reg}.")

    # 2b. Active Nigerian job boards default to Nigeria-eligible unless explicitly excluded above
    if is_ng_board:
        return _make_result("eligible", _NG_BOARD_ELIGIBLE_REASON)

    # 3. Explicit allowed residence scope does not include applicant's country or region
    if has_residence_scope and not in_allowed_code and not in_allowed_region:
        scope_names = list(eligibility.allowed_residence_countries or [])
        if not scope_names:
            scope_names = [country_name_for_code(c) or c for c in allowed_codes] + allowed_regions
        return _make_result("restricted", f"Applicant residence restricted to {', '.join(scope_names)}.")

    # 4. Relocation required to another country
    if eligibility.relocation_required and foreign_physical:
        return _make_result("restricted", f"Relocation to {phys_name} is required.")

    # 5. Onsite role in another country (unless explicitly permitted for applicant's country)
    if work_arrangement == "onsite" and foreign_physical and not in_allowed_code:
        return _make_result(
            "restricted",
            f"On-site role in {phys_name} requires physical attendance outside {country_name}.",
        )

    # 6. Hybrid role in another country always requires local office presence -> restricted (Bug #4).
    if work_arrangement == "hybrid" and foreign_physical and not in_allowed_code:
        return _make_result(
            "restricted",
            f"Hybrid role requires in-office attendance in {phys_name}.",
        )

    # 7. Incompatible local payroll requirement
    if has_foreign_payroll:
        req_labels = eligibility.payroll_requirements or [country_name_for_code(c) or c for c in payroll_codes]
        return _make_result("restricted", f"Employment restricted to local {', '.join(req_labels)} payroll.")

    # 8. Explicit country residence permission (unless blocked by single-country citizenship/payroll)
    if in_allowed_code:
        return _make_result("eligible", f"Explicitly permits applicants in {country_name}.")

    # 9. Local onsite or hybrid role located in applicant's own country
    if work_arrangement in ("onsite", "hybrid") and phys_code == cc:
        if citizenship_codes and cc not in citizenship_codes:
            return _make_result("unknown", "Citizenship requirement disclosed for local role.")
        return _make_result(
            "eligible",
            f"{work_arrangement.capitalize()} role located in {phys_name or country_name}.",
        )

    # 10. Explicit pan-regional remote permission (Africa / Sub-Saharan Africa / EU / EEA only)
    # Never assume uniform regional eligibility from bare region tags or non-remote hubs.
    if in_allowed_region:
        matching_uniform_regions = [
            r for r in allowed_regions if r in UNIFORM_CAPABLE_REGIONS and is_country_in_region(cc, r)
        ]
        conflicting_narrow_country = bool(
            (allowed_codes and not in_allowed_code and not eligibility.pan_regional_remote_confirmed)
            or (work_auth_codes and cc not in work_auth_codes and eligibility.visa_sponsorship_status == "not_available")
        )
        if (
            matching_uniform_regions
            and eligibility.pan_regional_remote_confirmed is True
            and work_arrangement == "remote"
            and not conflicting_narrow_country
            and not (foreign_physical and not eligibility.pan_regional_remote_confirmed)
        ):
            reg_label = ", ".join(matching_uniform_regions)
            return _make_result(
                "eligible",
                f"Explicitly permits remote applicants across {reg_label} (confirm country-specific contract terms).",
            )
        # Region matches (e.g., EMEA, Europe, LATAM, APAC, or bare EU/Africa tag without pan-regional remote confirmation)
        matched_reg_labels = [r for r in allowed_regions if is_country_in_region(cc, r)]
        return _make_result(
            "unknown",
            f"Scoped to {', '.join(matched_reg_labels)}; country-level eligibility for {country_name} is unconfirmed.",
        )

    # 11. Explicit worldwide remote
    if eligibility.global_remote_explicit:
        return _make_result("eligible", "Explicitly open worldwide / work from anywhere.")

    # 12. Work authorization / sponsorship / citizenship / clearance disclosures
    if eligibility.work_authorization_required and eligibility.visa_sponsorship_status == "not_available":
        if cc not in work_auth_codes and work_auth_codes:
            return _make_result(
                "likely_restricted",
                f"Requires {', '.join(eligibility.work_authorization_required)} work authorization with no sponsorship.",
            )
        return _make_result(
            "unknown",
            f"Discloses {', '.join(eligibility.work_authorization_required)} work authorization / no sponsorship without confirmed residence or physical attendance restriction.",
        )

    if eligibility.work_authorization_required:
        if cc not in work_auth_codes and work_auth_codes:
            return _make_result(
                "likely_restricted",
                f"Mentions {', '.join(eligibility.work_authorization_required)} work authorization — likely requires local work permit.",
            )
        return _make_result(
            "unknown",
            f"Discloses {', '.join(eligibility.work_authorization_required)} work authorization without confirmed residence or physical attendance restriction.",
        )

    if eligibility.visa_sponsorship_status == "not_available":
        if foreign_physical and phys_name:
            return _make_result(
                "likely_restricted",
                f"No visa sponsorship disclosed for {phys_name}-based role.",
            )
        return _make_result("unknown", "Visa sponsorship unavailable; geographic residence eligibility undisclosed.")

    if eligibility.citizenship_requirements or eligibility.security_clearance_required:
        if citizenship_codes and cc not in citizenship_codes:
            return _make_result(
                "likely_restricted",
                f"Likely restricted by citizenship or clearance requirement outside {country_name}.",
            )
        return _make_result("unknown", "Citizenship or security clearance requirement disclosed without residence ban.")

    # 13. Honest signal-based inference (Likely restricted / Likely open)
    if eligibility.likely_country_lock and eligibility.likely_country_lock != cc:
        lock_name = country_name_for_code(eligibility.likely_country_lock) or eligibility.likely_country_lock
        return _make_result(
            "likely_restricted",
            f"Listing signals suggest hiring is limited to {lock_name} — check posting before applying.",
        )

    if eligibility.us_benefits_clues and cc != "US" and not in_allowed_code and not eligibility.global_friendly_clues:
        return _make_result(
            "likely_restricted",
            "Mentions US-specific payroll/benefits (e.g. 401(k), W-2, or US state pay range) — likely US-only.",
        )

    local_cur = (eligibility.local_currency_code or "").upper()
    _currency_country = {"GBP": "GB", "CAD": "CA", "AUD": "AU", "NZD": "NZ", "INR": "IN", "ZAR": "ZA", "NGN": "NG", "KES": "KE", "GHS": "GH", "EGP": "EG", "BRL": "BR", "MXN": "MX"}
    if (
        local_cur in _currency_country
        and foreign_physical
        and _currency_country[local_cur] == phys_code
        and cc != phys_code
        and not eligibility.global_friendly_clues
    ):
        return _make_result(
            "likely_restricted",
            f"Listed in {phys_name} with local {local_cur} pay and no international remote note — likely {phys_name}-only.",
        )

    if eligibility.global_friendly_clues and work_arrangement == "remote" and not foreign_physical:
        return _make_result(
            "likely_open",
            "Remote distributed/async or EOR-friendly team with no country restriction listed — likely open.",
        )

    if eligibility.global_friendly_clues and work_arrangement == "remote" and not eligibility.us_benefits_clues:
        return _make_result(
            "likely_open",
            "Remote team mentions distributed/EOR/contractor hiring with no exclusion listed — likely open.",
        )

    if foreign_physical and phys_name and work_arrangement in ("unknown", "onsite") and not eligibility.global_friendly_clues:
        return _make_result(
            "likely_restricted",
            f"Listed in {phys_name} with no international remote signal — likely {phys_name}-based.",
        )

    if work_arrangement == "remote" and foreign_physical and phys_name and not eligibility.global_friendly_clues:
        return _make_result(
            "likely_restricted",
            f"Remote role tied to {phys_name} with no global/EOR mention — likely {phys_name}-only.",
        )

    return _make_result("unknown", None)


def apply_applicant_country_assessment(
    listing: JobListing,
    applicant_country: str | None,
) -> JobListing:
    """
    Return a shallow copy of ``listing`` with ``eligibility.applicant_assessment``
    populated for ``applicant_country`` without mutating cached objects.
    """
    if not applicant_country:
        return listing
    assessment = evaluate_eligibility_for_country(
        listing.eligibility,
        applicant_country,
        work_model=listing.work_model,
        location=listing.location,
        provider=listing.provider or listing.ats_source,
    )
    if listing.eligibility is None:
        updated_elig = JobEligibility(
            classification="unknown",
            applicant_assessment=assessment,
        )
    else:
        updated_elig = listing.eligibility.model_copy(update={"applicant_assessment": assessment})
    return listing.model_copy(update={"eligibility": updated_elig})


