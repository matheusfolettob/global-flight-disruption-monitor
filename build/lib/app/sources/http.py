"""Shared HTTP layer: one place for timeouts, error mapping, 429 handling and rate limits."""

import logging
import time
from collections import deque
from collections.abc import Callable
from typing import Any

import httpx

logger = logging.getLogger(__name__)


class SourceError(Exception):
    """A source failed in a way the caller should log and move on from."""

    def __init__(self, source: str, message: str):
        super().__init__(f"{source}: {message}")
        self.source = source


class AuthError(SourceError):
    """The key or token was refused (401/403). Retrying does not help."""


class QuotaExceeded(SourceError):
    """The source said the plan is used up (402/429), or our own budget stopped the call."""

    def __init__(self, source: str, message: str, retry_after: float | None = None):
        super().__init__(source, message)
        self.retry_after = retry_after


class Unavailable(SourceError):
    """Timeout, network error or 5xx. Worth retrying on the next cycle."""


class BadRequest(SourceError):
    """4xx other than auth and quota: our request is wrong."""


class RateLimiter:
    """Sliding one-minute window: waits instead of letting the source answer 429."""

    def __init__(
        self,
        per_minute: int | None,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
    ):
        self.per_minute = per_minute
        self.sleep = sleep
        self.clock = clock
        self._calls: deque[float] = deque()

    def wait(self, weight: int = 1) -> None:
        if not self.per_minute:
            return
        for _ in range(weight):
            now = self.clock()
            while self._calls and now - self._calls[0] >= 60:
                self._calls.popleft()
            if len(self._calls) >= self.per_minute:
                pause = 60 - (now - self._calls[0]) + 0.1
                logger.debug("rate limit: waiting %.1f s", pause)
                self.sleep(pause)
                now = self.clock()
                self._calls.popleft()
            self._calls.append(now)


def _retry_after(response: httpx.Response, *names: str) -> float | None:
    for name in (*names, "Retry-After"):
        value = response.headers.get(name)
        if value:
            try:
                return float(value)
            except ValueError:
                continue
    return None


SECRET_FIELDS = {"access_token", "refresh_token", "id_token", "client_secret", "token"}


def shorten(value, items: int = 3, depth: int = 0):
    """First items of every list and no secret fields: enough to see a response's shape."""
    if depth > 6:
        return "..."
    if isinstance(value, dict):
        return {
            k: "[removed]" if k.lower() in SECRET_FIELDS else shorten(v, items, depth + 1)
            for k, v in value.items()
        }
    if isinstance(value, list):
        head = [shorten(v, items, depth + 1) for v in value[:items]]
        return head + ([f"... {len(value) - items} more"] if len(value) > items else [])
    return value


def _record(source, method, path, params, body, response: httpx.Response) -> dict:
    try:
        payload = response.json() if response.content else None
    except ValueError:
        payload = response.text[:300]
    keep = ("x-rate-limit-remaining", "retry-after", "x-rate-limit-retry-after-seconds")
    return {
        "source": source,
        "request": {"method": method, "path": path, "params": params, "json": shorten(body)},
        "status": response.status_code,
        "headers": {k: v for k, v in response.headers.items() if k.lower() in keep},
        "response": shorten(payload),
    }


class JsonHttp:
    """Thin wrapper around ``httpx.Client`` that returns parsed JSON or raises SourceError."""

    def __init__(
        self,
        source: str,
        base_url: str,
        headers: dict[str, str] | None = None,
        timeout: float = 30,
        rate_limiter: RateLimiter | None = None,
        transport: httpx.BaseTransport | None = None,
        retry_after_headers: tuple[str, ...] = (),
    ):
        self.source = source
        self.limiter = rate_limiter or RateLimiter(None)
        self._retry_headers = retry_after_headers
        self.recorder: list[dict] | None = None
        """When set to a list, every exchange is appended to it (shortened, secrets removed)."""
        self._http = httpx.Client(
            base_url=base_url, headers=headers or {}, timeout=timeout, transport=transport
        )

    def request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json: Any = None,
        data: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
        weight: int = 1,
        allow_404: bool = False,
    ) -> tuple[Any, httpx.Response]:
        self.limiter.wait(weight)
        try:
            response = self._http.request(
                method, path, params=params, json=json, data=data, headers=headers
            )
        except httpx.TimeoutException as exc:
            raise Unavailable(self.source, f"{method} {path}: timed out") from exc
        except httpx.HTTPError as exc:
            raise Unavailable(self.source, f"{method} {path}: {exc}") from exc
        if self.recorder is not None:
            self.recorder.append(_record(self.source, method, path, params, json, response))
        self._raise_for(response, method, path, allow_404)
        if response.status_code == 404 and allow_404:
            return None, response
        if not response.content:
            return None, response
        try:
            return response.json(), response
        except ValueError as exc:
            raise Unavailable(self.source, f"{method} {path}: response is not JSON") from exc

    def get(self, path: str, **kwargs) -> Any:
        return self.request("GET", path, **kwargs)[0]

    def post(self, path: str, **kwargs) -> Any:
        return self.request("POST", path, **kwargs)[0]

    def _raise_for(self, response: httpx.Response, method: str, path: str, allow_404: bool):
        status = response.status_code
        if status < 400 or (status == 404 and allow_404):
            return
        detail = response.text[:300]
        where = f"{method} {path}"
        if status in (401, 403):
            raise AuthError(self.source, f"{where}: key refused ({status})")
        if status in (402, 429):
            raise QuotaExceeded(
                self.source,
                f"{where}: plan limit reached ({status})",
                _retry_after(response, *self._retry_headers),
            )
        if status >= 500:
            raise Unavailable(self.source, f"{where}: server error {status}")
        raise BadRequest(self.source, f"{where}: error {status}: {detail}")

    def close(self) -> None:
        self._http.close()
