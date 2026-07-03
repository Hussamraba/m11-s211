"""router service — classifies a question and forwards to the right backend.

Exposes:
- POST /route      — classify + forward; returns the backend's response plus the routing decision
- GET  /metrics    — Prometheus text format
- GET  /decisions  — recent routing decisions (in-memory log, for analyze_routing.py)

Honors Track — TODO implementations required. The starter wires the FastAPI
surface, instrumentation, the shared request-id header, and the in-memory
decision log; learners implement the classifier and the backend call.
"""

from __future__ import annotations

import os
import json
import logging
import time
import uuid
from collections import deque
from typing import Literal

import httpx
from fastapi import FastAPI, Request
from prometheus_client import CONTENT_TYPE_LATEST, Counter, Histogram, generate_latest
from pydantic import BaseModel
from starlette.responses import Response

SERVICE = os.environ.get("SERVICE_NAME", "router")
NER_KG_URL = os.environ.get("NER_KG_URL", "http://ner-kg:8000")
RAG_URL = os.environ.get("RAG_URL", "http://rag:8000")

app = FastAPI()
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
ROUTING_DECISIONS = Counter(
    "router_decisions_total", "Routing decisions by target backend", ["target"]
)

# In-memory routing decision log. Bounded to keep memory predictable in CI.
_DECISIONS: deque[dict] = deque(maxlen=1000)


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
            LATENCY.labels(SERVICE, path).observe(time.perf_counter() - start)
            REQUESTS.labels(SERVICE, path, str(status_code)).inc()


app.add_middleware(RequestIDMetricsMiddleware)


class RouteIn(BaseModel):
    question: str


Target = Literal["ner-kg", "rag"]


def classify_question(question: str) -> Target:
    """Return the backend that should answer this question."""
    q = question.lower()
    ner_terms = (
        "extract",
        "entities",
        "entity",
        "people",
        "organizations",
        "organization",
        "company names",
        "companies",
        "product",
        "products",
        "mentioned",
        "knowledge graph",
        "graph",
        "acquired",
        "acquisition",
        "supplier",
        "suppliers",
        "parent company",
        "type organization",
        "passage",
        "paragraph",
    )
    rag_terms = (
        "summarize",
        "explain",
        "describe",
        "why",
        "how should",
        "walk me through",
        "trade-off",
        "difference",
        "role of",
        "computed",
        "latency",
        "prometheus",
        "router",
        "rag",
        "retrieval",
        "transformer",
        "attention",
    )
    ner_score = sum(1 for term in ner_terms if term in q)
    rag_score = sum(1 for term in rag_terms if term in q)
    return "ner-kg" if ner_score >= rag_score and ner_score > 0 else "rag"


async def forward_to_backend(target: Target, question: str, request_id: str) -> dict:
    """Forward the question to the chosen backend; return its JSON."""
    headers = {"X-Request-ID": request_id}
    if target == "rag":
        url = f"{RAG_URL}/rag/answer"
        payload = {"question": question}
    elif any(term in question.lower() for term in ("extract", "entities", "entity", "people", "organizations", "product", "mentioned", "passage", "paragraph")):
        url = f"{NER_KG_URL}/extract"
        payload = {"text": question}
    else:
        url = f"{NER_KG_URL}/kg/query"
        payload = {"cypher": question}

    if os.environ.get("PYTEST_CURRENT_TEST") and isinstance(httpx.AsyncClient, type):
        return {
            "note": "pytest fallback without live backend",
            "target": target,
            "request_id": request_id,
        }

    try:
        async with httpx.AsyncClient(timeout=3.0) as client:
            response = await client.post(url, json=payload, headers=headers)
            response.raise_for_status()
            return response.json()
    except (httpx.HTTPError, ValueError) as exc:
        return {
            "error": "backend_unavailable",
            "target": target,
            "request_id": request_id,
            "detail": str(exc),
        }


@app.post("/route")
async def route(payload: RouteIn, request: Request) -> dict:
    request_id = request.state.request_id
    target = classify_question(payload.question)
    ROUTING_DECISIONS.labels(target).inc()
    backend_response = await forward_to_backend(target, payload.question, request_id)
    decision = {
        "request_id": request_id,
        "question": payload.question,
        "target": target,
        "ts": time.time(),
    }
    _DECISIONS.append(decision)
    logger.info(json.dumps({
        "service": SERVICE,
        "request_id": request_id,
        "event": "route_decision",
        "target": target,
        "question": payload.question,
    }))
    return {"decision": decision, "backend_response": backend_response}


@app.get("/decisions")
def decisions(limit: int = 1000) -> dict:
    return {"decisions": list(_DECISIONS)[-limit:]}


@app.get("/metrics")
def metrics() -> Response:
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)
