"""The dashboard and alert rules only reference metrics that exist."""

from __future__ import annotations

import json
import re
from pathlib import Path

from prometheus_client import generate_latest

from app.core.metrics import registry
from app.db.instrumentation import _operation
from ops.grafana import dashboard

ROOT = Path(__file__).resolve().parents[2]
DASHBOARD_JSON = ROOT / "ops/grafana/dashboards/snipvault.json"
ALERTS_YML = ROOT / "ops/prometheus/alerts.yml"
METRIC = re.compile(r"\bsnipvault_[a-z_]+")
HISTOGRAM_SUFFIXES = ("_bucket", "_count", "_sum")


def exposed_metric_names() -> set[str]:
    text = generate_latest(registry).decode()
    return set(re.findall(r"^# HELP (\S+)", text, flags=re.MULTILINE))


def base_name(name: str) -> str:
    for suffix in HISTOGRAM_SUFFIXES:
        if name.endswith(suffix):
            return name.removesuffix(suffix)
    return name


def dashboard_queries() -> list[str]:
    model = json.loads(DASHBOARD_JSON.read_text(encoding="utf-8"))
    return [target["expr"] for panel in model["panels"] for target in panel.get("targets", [])]


def test_committed_dashboard_matches_the_generator() -> None:
    # Edit ops/grafana/dashboard.py, then regenerate the JSON.
    assert DASHBOARD_JSON.read_text(encoding="utf-8") == dashboard.render()


def test_dashboard_queries_only_existing_metrics() -> None:
    used = {base_name(m) for expr in dashboard_queries() for m in METRIC.findall(expr)}

    assert used, "dashboard has no snipvault queries"
    assert used - exposed_metric_names() == set()


def test_alert_rules_only_reference_existing_metrics() -> None:
    used = {base_name(m) for m in METRIC.findall(ALERTS_YML.read_text(encoding="utf-8"))}

    assert used - exposed_metric_names() == set()


def test_every_app_metric_is_documented() -> None:
    documented = (ROOT / "docs/metrics.md").read_text(encoding="utf-8")

    # *_created series are prometheus_client's automatic timestamps, not metrics of ours.
    ours = {
        n
        for n in exposed_metric_names()
        if n.startswith("snipvault_") and not n.endswith("_created")
    }
    undocumented = ours
    undocumented = {name for name in undocumented if f"`{name}`" not in documented}

    assert undocumented == set()


def test_every_panel_uses_the_provisioned_datasource_and_ids_are_unique() -> None:
    model = json.loads(DASHBOARD_JSON.read_text(encoding="utf-8"))
    data_panels = [p for p in model["panels"] if p["type"] != "row"]

    assert all(p["datasource"]["uid"] == "prometheus" for p in data_panels)
    assert len({p["id"] for p in model["panels"]}) == len(model["panels"])


def test_query_operation_labels() -> None:
    assert _operation("SELECT 1") == "select"
    assert _operation("  update snippets SET views = views + 1") == "update"
    assert _operation("BEGIN") == "other"
    assert _operation("") == "other"
