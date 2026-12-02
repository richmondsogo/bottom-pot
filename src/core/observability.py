"""Process-local source telemetry for the Phase 1 pipeline foundation."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from enum import Enum
from threading import Lock

from loguru import logger


class SourceKind(str, Enum):
    ATS = "ats"
    NIGERIAN_BOARD = "nigerian_board"


class SourceOutcome(str, Enum):
    SUCCESS = "success"
    FAILURE = "failure"
    CANCELLED = "cancelled"


@dataclass(frozen=True)
class SourceTelemetryEvent:
    source: str
    kind: SourceKind
    outcome: SourceOutcome
    duration_ms: int
    result_count: int
    dropped_count: int = 0


@dataclass
class SourceTelemetrySummary:
    source: str
    kind: SourceKind
    runs: int = 0
    successful_runs: int = 0
    failed_runs: int = 0
    cancelled_runs: int = 0
    result_count: int = 0
    dropped_count: int = 0
    total_duration_ms: int = 0


@dataclass(frozen=True)
class LaneTelemetryEvent:
    lane: str
    outcome: SourceOutcome
    duration_ms: int
    result_count: int = 0


@dataclass
class LaneTelemetrySummary:
    lane: str
    runs: int = 0
    successful_runs: int = 0
    failed_runs: int = 0
    cancelled_runs: int = 0
    result_count: int = 0
    total_duration_ms: int = 0


@dataclass
class SearchRunTelemetrySummary:
    total_runs: int = 0
    index_only_runs: int = 0
    monitored_store_duration_ms_total: int = 0
    direct_board_routing_duration_ms_total: int = 0


class SourceTelemetry:
    """Thread-safe, in-memory source and lane metrics with structured completion logs."""

    def __init__(self) -> None:
        self._summaries: dict[tuple[str, SourceKind], SourceTelemetrySummary] = {}
        self._lane_summaries: dict[str, LaneTelemetrySummary] = {}
        self._search_run_summary = SearchRunTelemetrySummary()
        self._lock = Lock()

    def record(self, event: SourceTelemetryEvent) -> None:
        key = (event.source, event.kind)
        with self._lock:
            summary = self._summaries.setdefault(
                key,
                SourceTelemetrySummary(source=event.source, kind=event.kind),
            )
            summary.runs += 1
            summary.result_count += event.result_count
            summary.dropped_count += event.dropped_count
            summary.total_duration_ms += event.duration_ms
            if event.outcome is SourceOutcome.SUCCESS:
                summary.successful_runs += 1
            elif event.outcome is SourceOutcome.FAILURE:
                summary.failed_runs += 1
            else:
                summary.cancelled_runs += 1

        logger.bind(event="source_telemetry").info(
            json.dumps(
                {
                    "event": "source_telemetry",
                    **asdict(event),
                    "kind": event.kind.value,
                    "outcome": event.outcome.value,
                },
                default=str,
                sort_keys=True,
            )
        )

    def record_lane(self, event: LaneTelemetryEvent) -> None:
        """Record execution duration and outcome for a pipeline lane (e.g. monitored_store)."""
        with self._lock:
            summary = self._lane_summaries.setdefault(
                event.lane,
                LaneTelemetrySummary(lane=event.lane),
            )
            summary.runs += 1
            summary.result_count += event.result_count
            summary.total_duration_ms += event.duration_ms
            if event.outcome is SourceOutcome.SUCCESS:
                summary.successful_runs += 1
            elif event.outcome is SourceOutcome.FAILURE:
                summary.failed_runs += 1
            else:
                summary.cancelled_runs += 1

        logger.bind(event="lane_telemetry").info(
            json.dumps(
                {
                    "event": "lane_telemetry",
                    **asdict(event),
                    "outcome": event.outcome.value,
                },
                default=str,
                sort_keys=True,
            )
        )

    def lane_snapshot(self) -> list[LaneTelemetrySummary]:
        with self._lock:
            return [
                LaneTelemetrySummary(**asdict(summary))
                for _, summary in sorted(self._lane_summaries.items(), key=lambda item: item[0])
            ]

    def record_search_run(
        self,
        *,
        monitored_store_duration_ms: int | None = None,
        direct_board_routing_duration_ms: int | None = None,
        index_only: bool = False,
    ) -> None:
        """Record search-level lane timings and ``index_only`` summary."""
        with self._lock:
            self._search_run_summary.total_runs += 1
            if index_only:
                self._search_run_summary.index_only_runs += 1
            if monitored_store_duration_ms is not None:
                self._search_run_summary.monitored_store_duration_ms_total += int(monitored_store_duration_ms)
            if direct_board_routing_duration_ms is not None:
                self._search_run_summary.direct_board_routing_duration_ms_total += int(
                    direct_board_routing_duration_ms
                )

        logger.bind(event="search_run_telemetry").info(
            json.dumps(
                {
                    "direct_board_routing_duration_ms": direct_board_routing_duration_ms,
                    "event": "search_run_telemetry",
                    "index_only": bool(index_only),
                    "monitored_store_duration_ms": monitored_store_duration_ms,
                },
                sort_keys=True,
            )
        )

    def search_run_snapshot(self) -> SearchRunTelemetrySummary:
        with self._lock:
            return SearchRunTelemetrySummary(**asdict(self._search_run_summary))

    def snapshot(self) -> list[SourceTelemetrySummary]:
        with self._lock:
            return [
                SourceTelemetrySummary(**asdict(summary))
                for _, summary in sorted(
                    self._summaries.items(), key=lambda item: (item[0][0], item[0][1].value)
                )
            ]

    def reset(self) -> None:
        with self._lock:
            self._summaries.clear()
            self._lane_summaries.clear()
            self._search_run_summary = SearchRunTelemetrySummary()


source_telemetry = SourceTelemetry()
