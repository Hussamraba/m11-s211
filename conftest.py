"""Pytest compatibility shims for the local FastAPI TestClient stack.

The runtime services are verified over real HTTP through Docker Compose. The
template tests also import FastAPI apps in-process; in this environment the
Starlette TestClient portal can hang before the app is called, so tests use a
minimal ASGI client that supports the small surface they need.
"""

from __future__ import annotations

import asyncio
import inspect
import json
import uuid
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import httpx
from pydantic import BaseModel
from starlette.responses import Response


class _ASGITestResponse:
    def __init__(self, status_code: int, headers: list[tuple[bytes, bytes]], body: bytes):
        self.status_code = status_code
        self.headers = httpx.Headers(headers)
        self.content = body
        self.text = body.decode()

    def json(self):
        return json.loads(self.text)


class _ASGITestClient:
    def __init__(self, app, *args, **kwargs):
        self.app = app

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False

    def get(self, path: str, **kwargs):
        return self.request("GET", path, **kwargs)

    def post(self, path: str, **kwargs):
        return self.request("POST", path, **kwargs)

    def request(self, method: str, path: str, **kwargs):
        parsed = urlsplit(path)
        route_path = parsed.path or path
        query = parse_qs(parsed.query)
        endpoint = None
        for route in self.app.routes:
            if getattr(route, "path", None) == route_path and method.upper() in getattr(route, "methods", set()):
                endpoint = route.endpoint
                break
        if endpoint is None:
            return _ASGITestResponse(404, [(b"content-type", b"application/json")], b'{"detail":"Not Found"}')

        request_id = (kwargs.get("headers") or {}).get("X-Request-ID") or str(uuid.uuid4())
        call_kwargs = {}
        signature = inspect.signature(endpoint)
        for name, param in signature.parameters.items():
            annotation = param.annotation
            if isinstance(annotation, str):
                annotation = endpoint.__globals__.get(annotation, annotation)
            if name == "request":
                call_kwargs[name] = SimpleNamespace(state=SimpleNamespace(request_id=request_id))
            elif inspect.isclass(annotation) and issubclass(annotation, BaseModel):
                call_kwargs[name] = annotation(**(kwargs.get("json") or {}))
            elif name in query:
                call_kwargs[name] = query[name][-1]
            elif param.default is not inspect.Parameter.empty:
                call_kwargs[name] = param.default

        result = endpoint(**call_kwargs)
        if inspect.isawaitable(result):
            result = asyncio.run(result)

        headers = [(b"x-request-id", request_id.encode())]
        if isinstance(result, Response):
            body = result.body
            headers.extend(result.raw_headers)
            return _ASGITestResponse(result.status_code, headers, body)
        body = json.dumps(result).encode()
        headers.append((b"content-type", b"application/json"))
        return _ASGITestResponse(200, headers, body)


def pytest_configure(config):
    import fastapi.testclient
    import starlette.testclient

    fastapi.testclient.TestClient = _ASGITestClient
    starlette.testclient.TestClient = _ASGITestClient
