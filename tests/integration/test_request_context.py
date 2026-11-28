"""Request IDs, access logs, and metrics added by the request middleware."""

from __future__ import annotations

import httpx
import pytest
import structlog
from structlog.testing import capture_logs

from app.core.metrics import registry


async def test_generates_request_id_when_none_sent(client: httpx.AsyncClient) -> None:
    response = await client.get("/v1/health")

    request_id = response.headers["x-request-id"]
    assert len(request_id) == 32
    assert request_id.isalnum()


async def test_reuses_valid_incoming_request_id(client: httpx.AsyncClient) -> None:
    response = await client.get("/v1/health", headers={"X-Request-ID": "upstream-abc.123"})

    assert response.headers["x-request-id"] == "upstream-abc.123"


@pytest.mark.parametrize("bad_id", ["has spaces", "x" * 129, "semi;colon", ""])
async def test_replaces_unsafe_incoming_request_id(client: httpx.AsyncClient, bad_id: str) -> None:
    response = await client.get("/v1/health", headers={"X-Request-ID": bad_id})

    assert response.headers["x-request-id"] != bad_id
    assert len(response.headers["x-request-id"]) == 32


async def test_access_log_carries_request_id_and_route(client: httpx.AsyncClient) -> None:
    with capture_logs(processors=[structlog.contextvars.merge_contextvars]) as logs:
        response = await client.get("/v1/health")

    [entry] = [e for e in logs if e["event"] == "request"]
    assert entry["request_id"] == response.headers["x-request-id"]
    assert entry["route"] == "/v1/health"
    assert entry["status"] == 200
    assert entry["log_level"] == "info"


async def test_counts_requests_by_route_template(client: httpx.AsyncClient) -> None:
    labels = {"method": "GET", "route": "/v1/health", "status": "200"}
    before = registry.get_sample_value("snipvault_http_requests_total", labels) or 0.0

    await client.get("/v1/health")

    after = registry.get_sample_value("snipvault_http_requests_total", labels)
    assert after == before + 1


async def test_unmatched_paths_share_one_metric_label(client: httpx.AsyncClient) -> None:
    labels = {"method": "GET", "route": "<unmatched>", "status": "404"}
    before = registry.get_sample_value("snipvault_http_requests_total", labels) or 0.0

    await client.get("/v1/random-1")
    await client.get("/v1/random-2")

    assert registry.get_sample_value("snipvault_http_requests_total", labels) == before + 2


async def test_metrics_endpoint_exposes_prometheus_text(client: httpx.AsyncClient) -> None:
    await client.get("/v1/health")

    response = await client.get("/metrics")

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/plain")
    assert 'snipvault_http_requests_total{method="GET",route="/v1/health",status="200"}' in (
        response.text
    )
    assert "snipvault_http_request_duration_seconds_bucket" in response.text
