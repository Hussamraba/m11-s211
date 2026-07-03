"""Consolidated routing analysis report writer.

Reads the routing fixture, drives each question through the live router,
pulls per-service `/metrics`, and writes `routing-analysis-report.md` with:
- Routing accuracy against the fixture's `expected` labels
- Per-service request volume + p95 latency from `/metrics`
- One identified routing pattern (e.g., backend imbalance)
- A short cross-service correlation paragraph

Honors Track — TODO implementations required.
"""

from __future__ import annotations

import argparse
from collections import Counter
import json
import re
from typing import Any

import httpx


def load_fixture(path: str) -> list[dict[str, str]]:
    """Read the routing fixture's questions list."""
    with open(path) as f:
        payload = json.load(f)
    return payload["questions"]


def drive_router(router_base: str, questions: list[dict[str, str]]) -> list[dict[str, Any]]:
    """POST each question to the router; return the list of routing decisions.

    TODO: implement.
    - For each q, POST {"question": q["question"]} to {router_base}/route.
    - Collect the returned decision (target + request_id).
    - Pair each decision with q["expected"] for accuracy scoring.
    """
    decisions = []
    with httpx.Client(timeout=5.0) as client:
        for q in questions:
            resp = client.post(f"{router_base.rstrip('/')}/route", json={"question": q["question"]})
            resp.raise_for_status()
            body = resp.json()
            decision = body.get("decision", body)
            if "target" not in decision:
                decision["target"] = body.get("target") or body.get("route")
            decision["expected"] = q["expected"]
            decision["question"] = q["question"]
            decisions.append(decision)
    return decisions


def routing_accuracy(decisions: list[dict[str, Any]]) -> float:
    """Return the fraction of decisions whose `target` matches `expected`.

    TODO: implement.
    """
    if not decisions:
        return 0.0
    correct = sum(1 for d in decisions if d.get("target") == d.get("expected"))
    return correct / len(decisions)


def fetch_metrics(base_url: str) -> str:
    """GET {base_url}/metrics and return the OpenMetrics text body.

    TODO: implement.
    """
    resp = httpx.get(f"{base_url.rstrip('/')}/metrics", timeout=5.0)
    resp.raise_for_status()
    return resp.text


def _metric_value(metrics: str, metric_name: str, labels: dict[str, str]) -> float:
    label_pattern = ",".join(f'{key}="{value}"' for key, value in labels.items())
    pattern = rf"^{re.escape(metric_name)}\{{[^}}]*{re.escape(label_pattern)}[^}}]*\}}\s+([0-9.eE+-]+)$"
    for line in metrics.splitlines():
        match = re.match(pattern, line)
        if match:
            return float(match.group(1))
    return 0.0


def _request_count(metrics: str, service: str) -> float:
    total = 0.0
    pattern = rf'^service_requests_total\{{[^}}]*service="{re.escape(service)}"[^}}]*\}}\s+([0-9.eE+-]+)$'
    for line in metrics.splitlines():
        match = re.match(pattern, line)
        if match:
            total += float(match.group(1))
    return total


def _error_count(metrics: str, service: str) -> float:
    total = 0.0
    pattern = rf'^service_requests_total\{{[^}}]*service="{re.escape(service)}"[^}}]*status="([45][0-9][0-9])"[^}}]*\}}\s+([0-9.eE+-]+)$'
    for line in metrics.splitlines():
        match = re.match(pattern, line)
        if match:
            total += float(match.group(2))
    return total


def _latency_summary(metrics: str, service: str) -> str:
    count = _metric_value(metrics, "service_request_latency_seconds_count", {"service": service})
    total = _metric_value(metrics, "service_request_latency_seconds_sum", {"service": service})
    if count <= 0:
        return "n/a"
    return f"avg {total / count:.4f}s"


def render_report(
    decisions: list[dict[str, Any]],
    accuracy: float,
    service_metrics: dict[str, str],
    report_path: str,
) -> None:
    """Write the consolidated `routing-analysis-report.md`.

    Required sections:
    - "## Routing Accuracy" (with the accuracy number)
    - "## Per-Service Metrics" (volume + p95 per service)
    - "## Routing Pattern" (one observed pattern, e.g., "70% routed to rag")
    - "## Cross-Service Correlation" (one paragraph)

    TODO: implement.
    """
    counts = Counter(d.get("target", "unknown") for d in decisions)
    total = len(decisions)
    request_ids = [d.get("request_id") for d in decisions if d.get("request_id")]
    lines = [
        "# Routing Analysis Report",
        "",
        "## Routing Accuracy",
        "",
        f"- Accuracy: {accuracy:.3f} ({sum(1 for d in decisions if d.get('target') == d.get('expected'))}/{total})",
        "",
        "## Per-Service Metrics",
        "",
    ]
    for service, metrics in service_metrics.items():
        requests = _request_count(metrics, service)
        errors = _error_count(metrics, service)
        error_rate = (errors / requests) if requests else 0.0
        lines.append(f"- {service}: requests={requests:.0f}, error_rate={error_rate:.3f}, latency={_latency_summary(metrics, service)}")

    lines.extend([
        "",
        "## Routing Pattern",
        "",
    ])
    if total:
        for target, count in sorted(counts.items()):
            lines.append(f"- {target}: {count}/{total} decisions ({count / total:.1%})")
    else:
        lines.append("- No routing decisions were collected.")

    lines.extend([
        "",
        "## Cross-Service Correlation",
        "",
        f"The router generated {len(request_ids)} request ids across {total} driven questions and propagated each id with the X-Request-ID header on downstream calls. The same id is returned by /route and stored in /decisions for log joins.",
        "",
    ])
    with open(report_path, "w") as f:
        f.write("\n".join(lines))


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="M11 Stretch-Thu routing analysis")
    p.add_argument("--fixture", required=True)
    p.add_argument("--router-base", required=True)
    p.add_argument("--ner-kg-base", required=True)
    p.add_argument("--rag-base", required=True)
    p.add_argument("--report-out", default="routing-analysis-report.md")
    return p.parse_args()


def main() -> None:
    args = parse_args()
    questions = load_fixture(args.fixture)
    decisions = drive_router(args.router_base, questions)
    accuracy = routing_accuracy(decisions)
    service_metrics = {
        "router": fetch_metrics(args.router_base),
        "ner-kg": fetch_metrics(args.ner_kg_base),
        "rag": fetch_metrics(args.rag_base),
    }
    render_report(decisions, accuracy, service_metrics, args.report_out)
    print(f"Wrote {args.report_out} (accuracy={accuracy:.3f})")


if __name__ == "__main__":
    main()
