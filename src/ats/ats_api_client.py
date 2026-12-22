"""ATS API client registry re-exporting per-provider client modules."""

from __future__ import annotations

from src.ats.clients.ashby import (
    AshbyClient,
    ashby_payload_to_raw,
    enrich_ashby_board_identity,
)
from src.ats.clients.bamboohr import BambooHRClient
from src.ats.clients.common import (
    _TIMEOUT,
    _fallback,
    _first_name,
    _make_id,
    _normalize_employment,
    _normalize_work_model,
    _text_from_html,
    _unexpected_fetch_error_result,
)
from src.ats.clients.greenhouse import (
    GreenhouseClient,
    enrich_greenhouse_board_identity,
    greenhouse_payload_to_raw,
)
from src.ats.clients.lever import (
    LeverClient,
    enrich_lever_board_identity,
    lever_payload_to_raw,
)
from src.ats.clients.recruitee import (
    RecruiteeClient,
    enrich_recruitee_board_identity,
    recruitee_payload_to_raw,
)
from src.ats.clients.smartrecruiters import (
    SmartRecruitersClient,
    enrich_smartrecruiters_board_identity,
    smartrecruiters_payload_to_raw,
    validate_smartrecruiters_ref_url,
)
from src.ats.clients.workable import (
    _WORKABLE_TYPE_MAP,
    WorkableClient,
    _format_workable_location_item,
    enrich_workable_board_identity,
    workable_markdown_to_raw,
    workable_payload_to_raw,
    workable_widget_job_to_raw,
)
from src.ats.clients.workday import WorkdayClient

ATS_CLIENTS: dict[str, object] = {
    "greenhouse": GreenhouseClient(),
    "lever": LeverClient(),
    "ashby": AshbyClient(),
    "smartrecruiters": SmartRecruitersClient(),
    "workable": WorkableClient(),
    "bamboohr": BambooHRClient(),
    "recruitee": RecruiteeClient(),
    "workday": WorkdayClient(),
}

__all__ = [
    "ATS_CLIENTS",
    "AshbyClient",
    "BambooHRClient",
    "GreenhouseClient",
    "LeverClient",
    "RecruiteeClient",
    "SmartRecruitersClient",
    "WorkableClient",
    "WorkdayClient",
    "_TIMEOUT",
    "_WORKABLE_TYPE_MAP",
    "_fallback",
    "_first_name",
    "_format_workable_location_item",
    "_make_id",
    "_normalize_employment",
    "_normalize_work_model",
    "_text_from_html",
    "_unexpected_fetch_error_result",
    "ashby_payload_to_raw",
    "enrich_ashby_board_identity",
    "enrich_greenhouse_board_identity",
    "enrich_lever_board_identity",
    "enrich_recruitee_board_identity",
    "enrich_smartrecruiters_board_identity",
    "enrich_workable_board_identity",
    "greenhouse_payload_to_raw",
    "lever_payload_to_raw",
    "recruitee_payload_to_raw",
    "smartrecruiters_payload_to_raw",
    "validate_smartrecruiters_ref_url",
    "workable_markdown_to_raw",
    "workable_payload_to_raw",
    "workable_widget_job_to_raw",
]
