"""Fair queue selection helpers for periodic ATS board monitoring."""

from __future__ import annotations

from collections import defaultdict, deque
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from src.storage.company_board_registry import CompanyBoard


def _provider_round_robin(boards: list[CompanyBoard]) -> list[CompanyBoard]:
    """Interleave due boards across ATS providers so one provider cannot starve others."""
    buckets: dict[str, deque[CompanyBoard]] = defaultdict(deque)
    provider_order: list[str] = []
    for board in boards:
        key = (board.ats_provider or "").strip().lower()
        if key not in buckets:
            provider_order.append(key)
        buckets[key].append(board)

    ordered: list[CompanyBoard] = []
    while len(ordered) < len(boards):
        progressed = False
        for key in provider_order:
            queue = buckets[key]
            if queue:
                ordered.append(queue.popleft())
                progressed = True
        if not progressed:
            break
    return ordered


def select_fair_due_boards(
    due_verified: list[CompanyBoard],
    due_unpolled_candidates: list[CompanyBoard],
    limit: int,
) -> list[CompanyBoard]:
    """
    Combine due verified boards and due unpolled supported candidate boards cleanly.

    - Only processes ``monitoring_capability == 'supported'`` and eligible statuses
      (never provisional or rejected boards).
    - When no unpolled candidates exist, returns oldest-due verified boards first in
      exact ``due_verified`` order so backlog draining guarantees FIFO fairness.
    - When both pools have due boards, reserves up to half of the batch capacity for
      provider-diversified unpolled candidates so new boards do not remain stuck
      permanently behind frequently re-queued verified boards.
    """
    cap = max(0, int(limit))
    if cap == 0:
        return []

    eligible_verified = [
        b
        for b in due_verified
        if b.monitoring_capability == "supported"
        and b.verification_status in ("candidate", "verified")
    ]
    eligible_candidates = [
        b
        for b in due_unpolled_candidates
        if b.monitoring_capability == "supported"
        and b.verification_status == "candidate"
    ]

    if not eligible_candidates:
        return eligible_verified[:cap]
    if not eligible_verified:
        return _provider_round_robin(eligible_candidates)[:cap]

    diversified_candidates = _provider_round_robin(eligible_candidates)
    target_candidate_slots = min(len(diversified_candidates), max(1, cap // 2))
    target_verified_slots = cap - target_candidate_slots

    selected_verified = eligible_verified[:target_verified_slots]
    selected_candidates = diversified_candidates[:target_candidate_slots]

    remaining_cap = cap - (len(selected_verified) + len(selected_candidates))
    if remaining_cap > 0:
        if len(eligible_verified) > len(selected_verified):
            extra_v = eligible_verified[len(selected_verified) : len(selected_verified) + remaining_cap]
            selected_verified.extend(extra_v)
            remaining_cap -= len(extra_v)
        if remaining_cap > 0 and len(diversified_candidates) > len(selected_candidates):
            extra_c = diversified_candidates[
                len(selected_candidates) : len(selected_candidates) + remaining_cap
            ]
            selected_candidates.extend(extra_c)

    # Interleave verified and candidate boards evenly within the selected batch
    combined: list[CompanyBoard] = []
    v_idx = 0
    c_idx = 0
    while v_idx < len(selected_verified) or c_idx < len(selected_candidates):
        if v_idx < len(selected_verified):
            combined.append(selected_verified[v_idx])
            v_idx += 1
        if c_idx < len(selected_candidates):
            combined.append(selected_candidates[c_idx])
            c_idx += 1
    return combined[:cap]
