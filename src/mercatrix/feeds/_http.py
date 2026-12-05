"""One place that turns every HTTP or parse failure into FeedError, with a total deadline."""

from __future__ import annotations

import json
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Any

import httpcore
import httpx

from mercatrix.feeds.hub import FeedError

# Errors that bad data can raise while a reply is parsed. Network code is not wrapped in these.
PARSE_ERRORS = (
    ValueError, TypeError, KeyError, IndexError, AttributeError, OverflowError, OSError, ArithmeticError,
    RecursionError,  # deeply nested JSON
)


@contextmanager
def parsing(what: str) -> Iterator[None]:
    """Turn a parse or type error on a bad reply into FeedError; keep the original as the cause."""
    try:
        yield
    except FeedError:
        raise
    except PARSE_ERRORS as exc:
        raise FeedError(f"{what}: bad reply ({type(exc).__name__})") from exc


_tls = threading.local()  # the deadline (monotonic time) of the call running on this thread


def _left(timeout: float | None) -> float | None:
    """The time left for one network step: its own timeout, cut to what remains of the whole call."""
    deadline: float | None = getattr(_tls, "deadline", None)
    if deadline is None:
        return timeout
    left = deadline - time.monotonic()
    if left <= 0:
        raise httpcore.ReadTimeout("total deadline passed")
    return left if timeout is None else min(timeout, left)


class _DeadlineStream(httpcore.NetworkStream):
    def __init__(self, inner: httpcore.NetworkStream) -> None:
        self._inner = inner

    def read(self, max_bytes: int, timeout: float | None = None) -> bytes:
        return self._inner.read(max_bytes, _left(timeout))

    def write(self, buffer: bytes, timeout: float | None = None) -> None:
        self._inner.write(buffer, _left(timeout))

    def close(self) -> None:
        self._inner.close()

    def start_tls(self, ssl_context: Any, server_hostname: str | None = None,
                  timeout: float | None = None) -> httpcore.NetworkStream:
        return _DeadlineStream(self._inner.start_tls(ssl_context, server_hostname, _left(timeout)))

    def get_extra_info(self, info: str) -> Any:
        return self._inner.get_extra_info(info)


class DeadlineBackend(httpcore.NetworkBackend):
    """Cuts every connect, TLS, read and write to the time left in the current `request_json` call, so a
    server that drips its response head cannot hold the call past the deadline (R52)."""

    def __init__(self, inner: httpcore.NetworkBackend | None = None) -> None:
        self._inner = inner if inner is not None else httpcore.SyncBackend()

    def connect_tcp(self, host: str, port: int, timeout: float | None = None,
                    local_address: str | None = None, socket_options: Any = None) -> httpcore.NetworkStream:
        return _DeadlineStream(self._inner.connect_tcp(host, port, _left(timeout), local_address, socket_options))

    def sleep(self, seconds: float) -> None:
        self._inner.sleep(seconds)


def deadline_transport(backend: httpcore.NetworkBackend | None = None) -> httpx.HTTPTransport:
    """The transport for real feed clients: an httpx transport whose connection pool uses DeadlineBackend."""
    transport = httpx.HTTPTransport()
    transport._pool = httpcore.ConnectionPool(network_backend=DeadlineBackend(backend))
    return transport


def request_json(
    client: httpx.Client, method: str, url: str, timeout_s: float, *,
    clock: Callable[[], float] = time.monotonic, **kwargs: Any,
) -> Any:
    """One call. timeout_s limits each httpx phase and, in total, the whole call.

    The body: cut once the total passes timeout_s (checked between chunks, with `clock`).
    The connect, TLS and response head: cut by DeadlineBackend, if the client was built on
    `deadline_transport()` (make_feeds does this). A client on another transport (a test fake) has only
    the per-phase limits for these steps.
    """
    deadline = clock() + timeout_s
    previous = getattr(_tls, "deadline", None)
    _tls.deadline = time.monotonic() + timeout_s
    try:
        with client.stream(method, url, timeout=timeout_s, **kwargs) as resp:
            resp.raise_for_status()
            chunks: list[bytes] = []
            for chunk in resp.iter_bytes():
                chunks.append(chunk)
                if clock() > deadline:
                    raise FeedError(f"{method} {url}: total deadline {timeout_s}s passed")
        return json.loads(b"".join(chunks))
    except (httpx.HTTPError, ValueError, RecursionError) as exc:
        raise FeedError(f"{method} {url}: {type(exc).__name__}") from exc
    finally:
        _tls.deadline = previous
