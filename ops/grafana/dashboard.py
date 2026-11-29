"""Generates the SnipVault Grafana dashboard (dashboards as code).

    uv run python ops/grafana/dashboard.py > ops/grafana/dashboards/snipvault.json

Edit panels here, not in the JSON. A test fails if the committed JSON is out of
date, and another checks that every metric the dashboard queries exists.
"""

from __future__ import annotations

import json
import sys

DATASOURCE = {"type": "prometheus", "uid": "prometheus"}
WIDTH, HEIGHT = 12, 8

Panel = dict[str, object]


def timeseries(
    title: str, targets: list[tuple[str, str]], unit: str = "short", description: str = ""
) -> Panel:
    """A time-series panel; ``targets`` are (PromQL, legend) pairs."""
    return {
        "type": "timeseries",
        "title": title,
        "description": description,
        "datasource": DATASOURCE,
        "targets": [
            {
                "datasource": DATASOURCE,
                "expr": expr,
                "legendFormat": legend,
                "refId": chr(ord("A") + i),
            }
            for i, (expr, legend) in enumerate(targets)
        ],
        "fieldConfig": {"defaults": {"unit": unit}, "overrides": []},
        "options": {
            "legend": {"displayMode": "list", "placement": "bottom", "showLegend": True},
            "tooltip": {"mode": "multi", "sort": "desc"},
        },
    }


def stat(title: str, expr: str, description: str = "") -> Panel:
    """A single up/down number (1 = up)."""
    return {
        "type": "stat",
        "title": title,
        "description": description,
        "datasource": DATASOURCE,
        "targets": [{"datasource": DATASOURCE, "expr": expr, "refId": "A"}],
        "fieldConfig": {
            "defaults": {
                "mappings": [
                    {
                        "type": "value",
                        "options": {
                            "0": {"text": "DOWN", "color": "red"},
                            "1": {"text": "UP", "color": "green"},
                        },
                    }
                ],
                "thresholds": {
                    "mode": "absolute",
                    "steps": [{"color": "red", "value": None}, {"color": "green", "value": 1}],
                },
            },
            "overrides": [],
        },
        "options": {"colorMode": "background", "reduceOptions": {"calcs": ["lastNotNull"]}},
    }


def quantiles(metric: str, by: str = "") -> list[tuple[str, str]]:
    group = f"le, {by}" if by else "le"
    legend = f"p{{q}} {{{{{by}}}}}" if by else "p{q}"
    return [
        (
            f"histogram_quantile({q / 100}, sum by ({group}) (rate({metric}_bucket[5m])))",
            legend.format(q=q),
        )
        for q in (50, 95, 99)
    ]


ROWS: list[tuple[str, list[Panel]]] = [
    (
        "Health",
        [
            stat("API", 'max(up{job="snipvault-api"})', "Prometheus can scrape the API."),
            stat(
                "Worker",
                'max(up{job="snipvault-worker"})',
                "Prometheus can scrape a Celery worker.",
            ),
        ],
    ),
    (
        "Traffic",
        [
            timeseries(
                "Requests per second, by route",
                [("sum by (route) (rate(snipvault_http_requests_total[5m]))", "{{route}}")],
                "reqps",
            ),
            timeseries(
                "Server error rate (5xx share)",
                [
                    (
                        'sum(rate(snipvault_http_requests_total{status=~"5.."}[5m]))'
                        " / sum(rate(snipvault_http_requests_total[5m]))",
                        "5xx",
                    )
                ],
                "percentunit",
                "Alert fires above 5% for 5 minutes.",
            ),
            timeseries(
                "Latency (all routes)", quantiles("snipvault_http_request_duration_seconds"), "s"
            ),
            timeseries(
                "p95 latency, by route",
                [
                    (
                        "histogram_quantile(0.95, sum by (le, route) "
                        "(rate(snipvault_http_request_duration_seconds_bucket[5m])))",
                        "{{route}}",
                    )
                ],
                "s",
            ),
        ],
    ),
    (
        "Cache and search",
        [
            timeseries(
                "Cache hit ratio, by tier",
                [
                    (
                        'sum by (tier) (rate(snipvault_cache_lookups_total{result="hit"}[5m]))'
                        " / sum by (tier) (rate(snipvault_cache_lookups_total[5m]))",
                        "{{tier}}",
                    )
                ],
                "percentunit",
                "l1 = in-process LRU, l2 = Redis. Stale = present but outdated "
                "(another process edited it).",
            ),
            timeseries(
                "Cache lookups, by tier and result",
                [
                    (
                        "sum by (tier, result) (rate(snipvault_cache_lookups_total[5m]))",
                        "{{tier}} {{result}}",
                    )
                ],
                "ops",
            ),
            timeseries(
                "Autocomplete index rebuilds",
                [
                    ("sum(rate(snipvault_search_index_rebuilds_total[5m]))", "rebuilds/s"),
                    (
                        "histogram_quantile(0.95, sum by (le) "
                        "(rate(snipvault_search_index_rebuild_duration_seconds_bucket[5m])))",
                        "p95 duration (s)",
                    ),
                ],
            ),
            timeseries(
                "Redis errors, by operation",
                [("sum by (operation) (rate(snipvault_redis_errors_total[5m]))", "{{operation}}")],
                "ops",
                "Non-zero means degraded mode: requests fall back to Postgres.",
            ),
        ],
    ),
    (
        "Security",
        [
            timeseries(
                "Auth events",
                [("sum by (event) (rate(snipvault_auth_events_total[5m]))", "{{event}}")],
                "ops",
                "refresh_reuse_detected means a revoked token was replayed (likely theft).",
            ),
            timeseries(
                "Rate-limit rejections (429), by limiter",
                [
                    (
                        "sum by (limiter) (rate(snipvault_ratelimit_rejections_total[5m]))",
                        "{{limiter}}",
                    )
                ],
                "ops",
            ),
        ],
    ),
    (
        "Database",
        [
            timeseries(
                "Query p95, by operation",
                [
                    (
                        "histogram_quantile(0.95, sum by (le, operation) "
                        "(rate(snipvault_db_query_duration_seconds_bucket[5m])))",
                        "{{operation}}",
                    )
                ],
                "s",
            ),
            timeseries(
                "API connection pool",
                [("sum by (state) (snipvault_db_pool_connections)", "{{state}}")],
                "short",
                "Sustained overflow means the pool is too small or queries are slow.",
            ),
        ],
    ),
    (
        "Background jobs",
        [
            timeseries(
                "Jobs enqueued and completed",
                [
                    (
                        "sum by (task) (rate(snipvault_jobs_enqueued_total[5m]))",
                        "enqueued {{task}}",
                    ),
                    (
                        "sum by (task, outcome) (rate(snipvault_jobs_completed_total[5m]))",
                        "{{outcome}} {{task}}",
                    ),
                ],
                "ops",
            ),
            timeseries(
                "Job duration p95, by task",
                [
                    (
                        "histogram_quantile(0.95, sum by (le, task) "
                        "(rate(snipvault_job_duration_seconds_bucket[5m])))",
                        "{{task}}",
                    )
                ],
                "s",
            ),
        ],
    ),
]


def build() -> dict[str, object]:
    """The complete dashboard model, with rows and a two-column grid."""
    panels: list[Panel] = []
    y = 0
    for row_title, row_panels in ROWS:
        panels.append(
            {
                "type": "row",
                "title": row_title,
                "collapsed": False,
                "gridPos": {"h": 1, "w": 24, "x": 0, "y": y},
                "panels": [],
            }
        )
        y += 1
        for index, panel in enumerate(row_panels):
            panel["gridPos"] = {
                "h": HEIGHT,
                "w": WIDTH,
                "x": (index % 2) * WIDTH,
                "y": y + (index // 2) * HEIGHT,
            }
        panels.extend(row_panels)
        y += HEIGHT * ((len(row_panels) + 1) // 2)
    for panel_id, panel in enumerate(panels, start=1):
        panel["id"] = panel_id
    return {
        "uid": "snipvault-overview",
        "title": "SnipVault",
        "description": "Requests, errors, latency, cache, security, database, and background jobs.",
        "tags": ["snipvault"],
        "timezone": "utc",
        "schemaVersion": 39,
        "version": 1,
        "editable": False,
        "refresh": "30s",
        "time": {"from": "now-1h", "to": "now"},
        "panels": panels,
    }


def render() -> str:
    return json.dumps(build(), indent=2) + "\n"


if __name__ == "__main__":
    sys.stdout.write(render())
