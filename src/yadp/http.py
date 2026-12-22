"""Polite async HTTP: one rate limiter per exchange, retries with backoff."""

from __future__ import annotations

import asyncio
import logging
import random
import time

import httpx

log = logging.getLogger(__name__)

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

RETRY_STATUS = {429, 500, 502, 503, 504}


class BlockedError(RuntimeError):
    """The exchange refused the request (usually its CDN blocking the client)."""


class RateLimiter:
    """Spaces requests at least 1/rate seconds apart."""

    def __init__(self, rate_per_sec: float):
        self.interval = 1.0 / rate_per_sec if rate_per_sec > 0 else 0.0
        self._lock = asyncio.Lock()
        self._next = 0.0

    async def wait(self) -> None:
        async with self._lock:
            now = time.monotonic()
            delay = self._next - now
            if delay > 0:
                await asyncio.sleep(delay)
                now = time.monotonic()
            self._next = now + self.interval


class ExchangeClient:
    """An httpx client bound to one exchange's headers and rate limit."""

    def __init__(self, *, referer: str, rate_per_sec: float, timeout: float,
                 retries: int = 4, transport: httpx.AsyncBaseTransport | None = None):
        self.limiter = RateLimiter(rate_per_sec)
        self.retries = retries
        self.client = httpx.AsyncClient(
            headers={
                "User-Agent": USER_AGENT,
                "Accept": "application/json, text/plain, */*",
                "Accept-Language": "en-US,en;q=0.9",
                "Referer": referer.rstrip("/") + "/",
                "Origin": referer.rstrip("/"),
            },
            timeout=timeout,
            follow_redirects=True,
            transport=transport,
        )

    async def aclose(self) -> None:
        await self.client.aclose()

    async def get(self, url: str, params: dict | None = None, **kw) -> httpx.Response:
        last_exc: Exception | None = None
        for attempt in range(self.retries + 1):
            await self.limiter.wait()
            try:
                resp = await self.client.get(url, params=params, **kw)
            except httpx.ProxyError as exc:
                # A local proxy refusing the host will not change its mind on retry.
                raise BlockedError(f"proxy refused {url}: {exc}") from exc
            except (httpx.TransportError, httpx.TimeoutException) as exc:
                last_exc = exc
            else:
                if resp.status_code in (401, 403):
                    raise BlockedError(f"{resp.status_code} from {resp.request.url.host}")
                if resp.status_code not in RETRY_STATUS:
                    resp.raise_for_status()
                    return resp
                last_exc = httpx.HTTPStatusError(
                    f"{resp.status_code}", request=resp.request, response=resp)
            if attempt < self.retries:
                backoff = min(30.0, 2 ** attempt) + random.random()
                log.warning("retry %s in %.1fs: %s", url, backoff, last_exc)
                await asyncio.sleep(backoff)
        assert last_exc is not None
        raise last_exc

    async def get_json(self, url: str, params: dict | None = None):
        resp = await self.get(url, params=params)
        try:
            return resp.json()
        except ValueError as exc:
            raise BlockedError(f"non-JSON response from {url}: {resp.text[:120]!r}") from exc
