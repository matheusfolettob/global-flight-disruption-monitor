"""Recorded responses instead of the network: no test ever calls a real API."""

import json
from datetime import UTC, datetime

import httpx
import pytest

from app.sources.budget import Budget


class FakeApi:
    """Routes (method, path) to canned responses and records every request."""

    def __init__(self):
        self.routes: dict[tuple[str, str], list] = {}
        self.requests: list[httpx.Request] = []

    def add(self, method: str, path: str, body=None, status: int = 200, headers=None):
        self.routes.setdefault((method, path), []).append((status, body, headers or {}))
        return self

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        key = (request.method, request.url.path)
        if key not in self.routes:
            return httpx.Response(404, json={"error": f"no fake for {key}"})
        queue = self.routes[key]
        status, body, headers = queue.pop(0) if len(queue) > 1 else queue[0]
        content = b"" if body is None else json.dumps(body).encode()
        return httpx.Response(status, content=content, headers=headers)

    @property
    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self.handler)

    def params(self, i: int = -1) -> dict:
        return dict(self.requests[i].url.params)

    def body(self, i: int = -1):
        return json.loads(self.requests[i].content)


@pytest.fixture
def api() -> FakeApi:
    return FakeApi()


@pytest.fixture
def now() -> datetime:
    return datetime(2026, 11, 29, 12, 0, tzinfo=UTC)


@pytest.fixture
def budget(now) -> Budget:
    b = Budget(clock=lambda: now)
    b.add("opensky", "credits", 4000, "day", reserve=200)
    b.add("wingbits", "requests", 30000, "month")
    b.add("adsblol", "requests", 500, "day")
    b.add("fr24", "credits", 1500, "day")
    b.add("aeroapi", "usd", 4.5, "month")
    return b
