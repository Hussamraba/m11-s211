"""rag service — answers questions over a small grounded corpus.

Exposes:
- POST /rag/answer — RAG answer endpoint
- GET  /metrics    — Prometheus text format

Honors Track — TODO implementations required.
"""

from __future__ import annotations

import json
import logging
import os
import time
import uuid

from fastapi import FastAPI
from prometheus_client import CONTENT_TYPE_LATEST, Counter, Histogram, generate_latest
from pydantic import BaseModel
from starlette.responses import Response

SERVICE = os.environ.get("SERVICE_NAME", "rag")
app = FastAPI()

# Structured logger -- emits one JSON line per request that includes the
# X-Request-ID so cross-service logs can be joined by id (Task 4 in the
# learner guide).
logging.basicConfig(level=logging.INFO, format="%(message)s")
logger = logging.getLogger(SERVICE)


REQUESTS = Counter(
    "service_requests_total", "Requests per endpoint", ["service", "endpoint", "status"]
)
LATENCY = Histogram(
    "service_request_latency_seconds",
    "Request latency by endpoint",
    ["service", "endpoint"],
)


class RequestIDMetricsMiddleware:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        headers = {key.lower(): value for key, value in scope.get("headers", [])}
        request_id = headers.get(b"x-request-id", str(uuid.uuid4()).encode()).decode()
        scope.setdefault("state", {})["request_id"] = request_id
        path = scope.get("path", "")
        status_code = 500
        start = time.perf_counter()

        async def send_with_request_id(message):
            nonlocal status_code
            if message["type"] == "http.response.start":
                status_code = message["status"]
                message.setdefault("headers", []).append((b"x-request-id", request_id.encode()))
            await send(message)

        try:
            await self.app(scope, receive, send_with_request_id)
        finally:
            elapsed_ms = (time.perf_counter() - start) * 1000.0
            LATENCY.labels(SERVICE, path).observe(elapsed_ms / 1000.0)
            REQUESTS.labels(SERVICE, path, str(status_code)).inc()
            logger.info(json.dumps({
                "service": SERVICE,
                "request_id": request_id,
                "path": path,
                "status": status_code,
                "latency_ms": round(elapsed_ms, 3),
            }))


app.add_middleware(RequestIDMetricsMiddleware)


class AnswerIn(BaseModel):
    question: str


@app.post("/rag/answer")
def answer(payload: AnswerIn) -> dict:
    """Answer from a tiny local corpus used for stretch verification."""
    question = payload.question.lower()
    corpus = [
        (
            "transformer-attention",
            "Transformer attention compares query, key, and value vectors so each token can weight the context that matters most.",
        ),
        (
            "f1-metrics",
            "Micro F1 pools decisions across classes, while macro F1 averages per-class scores and exposes minority-class weakness.",
        ),
        (
            "latency-load",
            "Latency-vs-load profiling increases traffic while measuring tail latency, saturation, and error rate for the inference service.",
        ),
        (
            "prometheus-histograms",
            "Prometheus histograms aggregate latency buckets across instances, which makes service-level percentile estimation practical.",
        ),
        (
            "agent-router",
            "A router in a multi-agent system chooses the next tool or backend and records the decision for observability.",
        ),
        (
            "rag-grounding",
            "RAG grounding rate is the share of answers supported by retrieved evidence rather than unsupported model recall.",
        ),
        (
            "retrieval-modes",
            "Vector retrieval matches semantic similarity; keyword retrieval matches lexical terms and exact phrases.",
        ),
    ]
    tokens = {token.strip(".,?!:;") for token in question.split() if len(token) > 3}
    scored = []
    for source, text in corpus:
        score = sum(1 for token in tokens if token in text.lower() or token in source)
        if score:
            scored.append((score, source, text))
    if not scored:
        return {
            "answer": "I do not have a grounded source for that question.",
            "sources": [],
        }
    scored.sort(reverse=True)
    _, source, text = scored[0]
    return {"answer": text, "sources": [source]}


@app.get("/metrics")
def metrics() -> Response:
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)
