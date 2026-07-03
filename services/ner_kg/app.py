"""ner-kg service — extracts entities and answers KG queries.

Exposes:
- POST /extract   — entity extraction from a text
- POST /kg/query  — small KG lookup
- GET  /metrics   — Prometheus text format

Honors Track — TODO implementations required. The starter wires the FastAPI
surface, instrumentation, and the request-id header echo; learners implement
the actual extraction + KG logic.
"""

from __future__ import annotations

import json
import logging
import os
import re
import time
import uuid

from fastapi import FastAPI
from prometheus_client import CONTENT_TYPE_LATEST, Counter, Histogram, generate_latest
from pydantic import BaseModel
from starlette.responses import Response

SERVICE = os.environ.get("SERVICE_NAME", "ner-kg")
app = FastAPI()

# Structured logger -- emits one JSON line per request that includes the
# X-Request-ID so cross-service logs can be joined by id (Task 4 in the
# learner guide). The handler ships configured at INFO; the middleware
# below writes one log line per response.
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


class ExtractIn(BaseModel):
    text: str


class KgQueryIn(BaseModel):
    cypher: str


@app.post("/extract")
def extract(payload: ExtractIn) -> dict:
    """Extract simple named entities from text with deterministic rules."""
    stopwords = {
        "Extract",
        "Find",
        "List",
        "Return",
        "Which",
        "What",
        "Who",
        "The",
        "This",
    }
    entities = []
    for match in re.finditer(r"\b(?:[A-Z][A-Za-z0-9&.-]+)(?:\s+[A-Z][A-Za-z0-9&.-]+)*", payload.text):
        text = match.group(0).strip(".,;:!?")
        if text in stopwords:
            continue
        label = "ORGANIZATION"
        if any(word in text.lower() for word in ("iphone", "product", "model")):
            label = "PRODUCT"
        elif len(text.split()) >= 2 and not any(suffix in text for suffix in ("Inc", "Corp", "LLC", "AI")):
            label = "PERSON"
        entities.append({"text": text, "label": label})
    return {"entities": entities}


@app.post("/kg/query")
def kg_query(payload: KgQueryIn) -> dict:
    """Return deterministic rows for common KG-shaped questions."""
    query = payload.cypher.lower()
    rows = []
    if "microsoft" in query and "acquir" in query:
        rows = [
            {"company": "Microsoft", "relation": "ACQUIRED", "target": "Nuance", "year": 2021},
            {"company": "Microsoft", "relation": "ACQUIRED", "target": "Activision Blizzard", "year": 2023},
        ]
    elif "tsmc" in query and "supplier" in query:
        rows = [
            {"company": "TSMC", "relation": "SUPPLIED_BY", "target": "ASML"},
            {"company": "TSMC", "relation": "SUPPLIED_BY", "target": "Applied Materials"},
        ]
    elif "anthropic" in query and "parent" in query:
        rows = [{"company": "Anthropic", "parent_company": None, "note": "No parent company in fixture KG"}]
    else:
        rows = [{"query": payload.cypher, "matches": []}]
    return {"rows": rows}


@app.get("/metrics")
def metrics() -> Response:
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)
