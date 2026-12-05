"""Polite page sources.

HttpSource   fetches over HTTP: strictly sequential, at most ~2 requests a second, and it
             REFUSES any URL with a query string. A query-string "cache bust" forces an uncached
             render on the origin, so sweeps use plain URLs only and record the CDN cache headers.
             A single, explicitly allowed URL may be busted (``allow_bust``) to confirm one fix.
DirSource    reads files from a folder (an origin mirror, a build output, or test fixtures).
"""
from __future__ import annotations

import os
import threading
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field

DEFAULT_RATE = 2.0  # requests per second, hard ceiling


class QueryStringRefused(ValueError):
    pass


@dataclass
class Response:
    status: int
    body: bytes
    headers: dict = field(default_factory=dict)

    @property
    def text(self) -> str:
        return self.body.decode("utf-8", "replace")

    @property
    def cache(self) -> dict:
        return {k: self.headers[k] for k in ("cf-cache-status", "age", "last-modified") if k in self.headers}


class HttpSource:
    def __init__(self, base: str, rate: float = DEFAULT_RATE, clock=time.monotonic, sleep=time.sleep,
                 user_agent: str | None = None, timeout: int = 30, allow_bust: frozenset = frozenset(), max_bust: int = 3):
        if rate > DEFAULT_RATE:
            raise ValueError(f"rate limit is capped at {DEFAULT_RATE} requests/second")
        self.base = base.rstrip("/")
        self.min_gap = 1.0 / rate
        self.clock, self.sleep = clock, sleep
        self.user_agent = user_agent or os.environ.get("QC_USER_AGENT", "qcpipe/1.0 (+polite)")
        self.timeout = timeout
        self.allow_bust = set(allow_bust)
        self.max_bust = max_bust
        self._busts = 0
        self._last = None
        self._lock = threading.Lock()  # one request at a time, no parallel workers

    def get(self, path: str) -> Response:
        url = path if path.startswith("http") else self.base + path
        if "?" in url:
            if url not in self.allow_bust or self._busts >= self.max_bust:
                raise QueryStringRefused(f"query strings are refused (no cache-bust sweeps): {url}")
            self._busts += 1
        with self._lock:
            if self._last is not None:
                wait = self.min_gap - (self.clock() - self._last)
                if wait > 0:
                    self.sleep(wait)
            self._last = self.clock()
            req = urllib.request.Request(url, headers={"User-Agent": self.user_agent})
            try:
                with urllib.request.urlopen(req, timeout=self.timeout) as r:
                    return Response(r.status, r.read(), {k.lower(): v for k, v in r.headers.items()})
            except urllib.error.HTTPError as ex:
                return Response(ex.code, b"", {k.lower(): v for k, v in ex.headers.items()})
            except Exception as ex:  # noqa: BLE001 - network failure is a QC finding, not a crash
                return Response(0, str(ex).encode(), {})


class DirSource:
    def __init__(self, root: str):
        self.root = root

    def get(self, path: str) -> Response:
        rel = path.split("://", 1)[-1] if path.startswith("http") else path
        if path.startswith("http"):
            rel = "/" + rel.split("/", 1)[-1] if "/" in rel else "/"
        rel = rel.split("?")[0].lstrip("/")
        target = os.path.join(self.root, rel or "index.html")
        if os.path.isdir(target):
            target = os.path.join(target, "index.html")
        if not os.path.exists(target):
            return Response(404, b"")
        with open(target, "rb") as fh:
            return Response(200, fh.read())


def make_source(base: str, **kw):
    return HttpSource(base, **kw) if base.startswith("http") else DirSource(base)
