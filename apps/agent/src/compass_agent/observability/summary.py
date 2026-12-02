"""Fixed read-only comparison built from the public Langfuse Metrics API.

The endpoint accepts only two configured Provider ids and one of three windows. The
server resolves each Provider's current model identifier, then issues fourteen fixed
aggregation queries (seven per model). No browser-provided query JSON, pagination
scan or trace group-by crosses this boundary.
"""

from __future__ import annotations

import asyncio
import base64
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

import httpx

from compass_agent.schemas import ModelComparison, ModelComparisonRow

WINDOWS: dict[str, timedelta] = {
    "1h": timedelta(hours=1),
    "24h": timedelta(hours=24),
    "7d": timedelta(days=7),
}
MAX_QUERIES = 24
MAX_CONCURRENCY = 4
QUERY_TIMEOUT_S = 2.0
TOTAL_BUDGET_S = 8.0
MAX_RESPONSE_BYTES = 256 * 1024
MAX_ROWS = 100
STATUSES: tuple[str, ...] = ("completed", "failed", "canceled", "incomplete")

type Window = Literal["1h", "24h", "7d"]

_COUNT: list[dict[str, str]] = [{"measure": "count", "aggregation": "count"}]
_COUNT_LATENCY: list[dict[str, str]] = [
    {"measure": "count", "aggregation": "count"},
    {"measure": "latency", "aggregation": "avg"},
]
_ATTEMPT_METRICS: list[dict[str, str]] = [
    {"measure": "count", "aggregation": "count"},
    {"measure": "inputTokens", "aggregation": "sum"},
    {"measure": "outputTokens", "aggregation": "sum"},
    {"measure": "totalCost", "aggregation": "sum"},
]


class ObservabilityQueryError(Exception):
    """The comparison cannot be produced without inventing data."""


@dataclass(frozen=True, slots=True)
class ProviderTarget:
    provider_id: Any
    model: str


@dataclass(slots=True)
class _Query:
    key: str
    filters: list[dict[str, str]]
    metrics: list[dict[str, str]]


def _where(column: str, value: str) -> dict[str, str]:
    return {"column": column, "operator": "=", "value": value, "type": "string"}


def _metadata_where(key: str, value: str) -> dict[str, str]:
    # Langfuse v4 exposes OTel metadata through one object column; the key selects
    # the registered business field and keeps the filter server-side.
    return {
        "column": "metadata",
        "operator": "=",
        "key": key,
        "value": value,
        "type": "stringObject",
    }


def _number(value: object) -> float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        number = float(value)
        return number if number == number and number not in {float("inf"), float("-inf")} else None
    return None


def _measure(row: dict[str, Any], measure: str, aggregation: str) -> float | None:
    for key in (
        f"{aggregation}_{measure}",
        f"{measure}_{aggregation}",
        f"{measure}.{aggregation}",
        measure,
        aggregation,
    ):
        if key in row:
            value = row[key]
            if isinstance(value, dict):
                for inner in (aggregation, "value", "sum", "avg"):
                    number = _number(value.get(inner))
                    if number is not None:
                        return number
                return None
            number = _number(value)
            if number is not None:
                return number
    return None


class LangfuseMetricsClient:
    def __init__(
        self,
        base_url: str,
        public_key: str,
        secret_key: str,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        timeout: float = QUERY_TIMEOUT_S,
    ) -> None:
        self._origin = base_url.rstrip("/")
        token = base64.b64encode(f"{public_key}:{secret_key}".encode()).decode("ascii")
        self._authorization = f"Basic {token}"
        self._transport = transport
        self._timeout = timeout

    def _client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            base_url=self._origin,
            timeout=self._timeout,
            transport=self._transport,
            headers={"Authorization": self._authorization, "Accept": "application/json"},
            limits=httpx.Limits(max_connections=MAX_CONCURRENCY),
            trust_env=False,
        )

    async def aggregate(
        self,
        *,
        filters: list[dict[str, str]],
        metrics: list[dict[str, str]],
        start: datetime,
        end: datetime,
        client: httpx.AsyncClient,
    ) -> list[dict[str, Any]]:
        # Langfuse v4 takes one JSON query parameter; httpx URL-encodes the string.
        query = {
            "view": "observations",
            "metrics": metrics,
            "filters": filters,
            "fromTimestamp": start.isoformat().replace("+00:00", "Z"),
            "toTimestamp": end.isoformat().replace("+00:00", "Z"),
            "config": {"row_limit": MAX_ROWS},
        }
        try:
            response = await client.get("/api/public/v2/metrics", params={"query": _dumps(query)})
        except Exception as exc:
            raise ObservabilityQueryError("metrics request failed") from exc
        if response.status_code != 200:
            raise ObservabilityQueryError("metrics request rejected")
        if len(response.content) > MAX_RESPONSE_BYTES:
            raise ObservabilityQueryError("metrics response too large")
        try:
            payload = response.json()
        except ValueError as exc:
            raise ObservabilityQueryError("metrics response is not JSON") from exc
        rows = payload.get("data") if isinstance(payload, dict) else None
        if not isinstance(rows, list) or len(rows) > MAX_ROWS:
            raise ObservabilityQueryError("unexpected metrics payload")
        return [row for row in rows if isinstance(row, dict)]


def _dumps(value: object) -> str:
    import json

    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True)


def _logical_filters(target: ProviderTarget, status: str | None) -> list[dict[str, str]]:
    filters = [
        _where("name", "compass.logical"),
        _where("environment", "local"),
        _metadata_where("stage", "inference"),
        _metadata_where("provider_id", str(target.provider_id)),
        _metadata_where("model", target.model),
    ]
    if status is not None:
        filters.append(_metadata_where("status", status))
    return filters


def _attempt_filters(target: ProviderTarget, extra: list[dict[str, str]] | None = None) -> list:
    return [
        _where("name", "compass.attempt"),
        _where("environment", "local"),
        _metadata_where("stage", "inference"),
        _metadata_where("provider_id", str(target.provider_id)),
        _metadata_where("model", target.model),
        *(extra or []),
    ]


def plan(targets: list[ProviderTarget]) -> list[_Query]:
    queries: list[_Query] = []
    for target in targets:
        prefix = str(target.provider_id)
        for status in STATUSES:
            queries.append(
                _Query(
                    key=f"{prefix}:{status}",
                    filters=_logical_filters(target, status),
                    metrics=_COUNT_LATENCY,
                )
            )
        queries.append(
            _Query(
                key=f"{prefix}:attempt",
                filters=_attempt_filters(target),
                metrics=_ATTEMPT_METRICS,
            )
        )
        queries.append(
            _Query(
                key=f"{prefix}:unknown_usage",
                filters=_attempt_filters(target, [_metadata_where("usage_complete", "false")]),
                metrics=_COUNT,
            )
        )
        queries.append(
            _Query(
                key=f"{prefix}:unknown_cost",
                filters=_attempt_filters(target, [_metadata_where("cost_state", "unknown")]),
                metrics=_COUNT,
            )
        )
    if len(queries) > MAX_QUERIES:
        raise ObservabilityQueryError("query budget exceeded")
    return queries


async def _run(
    client: LangfuseMetricsClient,
    targets: list[ProviderTarget],
    start: datetime,
    end: datetime,
) -> dict[str, list[dict[str, Any]] | Exception]:
    queries = plan(targets)
    results: dict[str, list[dict[str, Any]] | Exception] = {}
    semaphore = asyncio.Semaphore(MAX_CONCURRENCY)
    http = client._client()
    try:

        async def one(query: _Query) -> None:
            async with semaphore:
                try:
                    results[query.key] = await client.aggregate(
                        filters=query.filters,
                        metrics=query.metrics,
                        start=start,
                        end=end,
                        client=http,
                    )
                except Exception as exc:  # captured per fixed query
                    results[query.key] = exc

        try:
            async with asyncio.timeout(TOTAL_BUDGET_S):
                await asyncio.gather(*(one(query) for query in queries))
        except TimeoutError:
            # Missing results stay unavailable; the endpoint never fabricates a value.
            pass
    finally:
        await http.aclose()
    return results


def _first_value(
    rows: list[dict[str, Any]] | Exception | None, measure: str, aggregation: str
) -> float | None:
    if isinstance(rows, Exception) or not rows:
        return None
    return _measure(rows[0], measure, aggregation)


def _count_value(rows: list[dict[str, Any]] | Exception | None) -> float | None:
    """A successful query with no matching rows is a real zero for count."""

    if rows is None or isinstance(rows, Exception):
        return None
    if not rows:
        return 0.0
    return _measure(rows[0], "count", "count")


def _row(
    target: ProviderTarget, results: dict[str, list[dict[str, Any]] | Exception]
) -> ModelComparisonRow:
    prefix = str(target.provider_id)
    counts: dict[str, int] = {}
    latencies: dict[str, float] = {}
    status_ok = True
    for status in STATUSES:
        rows = results.get(f"{prefix}:{status}")
        count = _count_value(rows)
        latency = _first_value(rows, "latency", "avg")
        if count is None:
            status_ok = False
            break
        counts[status] = int(count)
        if latency is not None:
            latencies[status] = latency
    if not status_ok:
        return ModelComparisonRow(
            provider_id=target.provider_id,
            model=target.model,
            data_state="unavailable",
        )
    logical_count = sum(counts.values())
    success_rate = round(counts["completed"] / logical_count, 6) if logical_count > 0 else None
    mean_duration: float | None = None
    if logical_count > 0:
        weighted = 0.0
        covered = 0
        complete_latency = True
        for status in STATUSES:
            if counts[status] == 0:
                # A status with no samples contributes nothing and has no latency row.
                continue
            if status not in latencies:
                complete_latency = False
                break
            weighted += latencies[status] * counts[status]
            covered += counts[status]
        if complete_latency and covered > 0:
            mean_duration = round(weighted / covered, 3)

    attempt_rows = results.get(f"{prefix}:attempt")
    attempt_count = _count_value(attempt_rows)
    if attempt_count is None:
        return ModelComparisonRow(
            provider_id=target.provider_id,
            model=target.model,
            logical_count=logical_count,
            completed=counts["completed"],
            failed=counts["failed"],
            canceled=counts["canceled"],
            incomplete=counts["incomplete"],
            success_rate=success_rate,
            mean_duration_ms=mean_duration,
            data_state="unavailable",
        )
    known_input = _first_value(attempt_rows, "inputTokens", "sum")
    known_output = _first_value(attempt_rows, "outputTokens", "sum")
    known_cost = _first_value(attempt_rows, "totalCost", "sum")
    unknown_usage = _count_value(results.get(f"{prefix}:unknown_usage"))
    unknown_cost = _count_value(results.get(f"{prefix}:unknown_cost"))
    # Langfuse sums a missing cost as zero. With an unknown attempt, a zero sum is
    # not a confirmed free call, so report no known cost rather than USD 0.
    reported_cost = known_cost
    if (unknown_cost or 0) > 0 and (reported_cost is None or reported_cost == 0):
        reported_cost = None
    partial = False
    if unknown_usage is None or unknown_cost is None:
        partial = True
    if (unknown_usage or 0) > 0 or (unknown_cost or 0) > 0:
        partial = True
    return ModelComparisonRow(
        provider_id=target.provider_id,
        model=target.model,
        logical_count=logical_count,
        completed=counts["completed"],
        failed=counts["failed"],
        canceled=counts["canceled"],
        incomplete=counts["incomplete"],
        success_rate=success_rate,
        mean_duration_ms=mean_duration,
        attempt_count=int(attempt_count),
        known_input_tokens=int(known_input) if known_input is not None else None,
        known_output_tokens=int(known_output) if known_output is not None else None,
        unknown_usage_attempts=int(unknown_usage) if unknown_usage is not None else None,
        known_estimated_usd=round(reported_cost, 6) if reported_cost is not None else None,
        unknown_cost_attempts=int(unknown_cost) if unknown_cost is not None else None,
        data_state="partial" if partial else "complete",
    )


async def build_comparison(
    *,
    client: LangfuseMetricsClient,
    targets: list[ProviderTarget],
    window: Window,
    sample_ratio: float,
    now: datetime | None = None,
) -> ModelComparison:
    if window not in WINDOWS:
        raise ObservabilityQueryError("unsupported window")
    end = (now or datetime.now(UTC)).astimezone(UTC).replace(microsecond=0)
    start = end - WINDOWS[window]
    results = await _run(client, targets, start, end)
    rows = [_row(target, results) for target in targets]
    states = {row.data_state for row in rows}
    overall: Literal["complete", "partial", "unavailable"]
    if states == {"complete"}:
        overall = "complete"
    elif states == {"unavailable"}:
        overall = "unavailable"
    else:
        overall = "partial"
    return ModelComparison(
        window=window,
        environment="local",
        from_timestamp=start,
        to_timestamp=end,
        sample_ratio=sample_ratio,
        data_state=overall,
        rows=rows,
    )
