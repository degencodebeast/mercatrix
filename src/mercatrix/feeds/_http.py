"""One place that turns every HTTP or parse failure into FeedError, with a total deadline."""

from __future__ import annotations

import json
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Any

import httpx

from mercatrix.feeds.hub import FeedError

# Errors that bad data can raise while a reply is parsed. Network code is not wrapped in these.
PARSE_ERRORS = (ValueError, TypeError, KeyError, IndexError, AttributeError, OverflowError, OSError, ArithmeticError)


@contextmanager
def parsing(what: str) -> Iterator[None]:
    """Turn a parse or type error on a bad reply into FeedError; keep the original as the cause."""
    try:
        yield
    except FeedError:
        raise
    except PARSE_ERRORS as exc:
        raise FeedError(f"{what}: bad reply ({type(exc).__name__})") from exc


def request_json(
    client: httpx.Client, method: str, url: str, timeout_s: float, *,
    clock: Callable[[], float] = time.monotonic, **kwargs: Any,
) -> Any:
    """One call. timeout_s limits each httpx phase and, in total, the whole call including the body.

    A body that drips in is cut once the total passes timeout_s. One blocked read can still run to
    its own per-phase limit, so the worst case is about twice timeout_s.
    """
    deadline = clock() + timeout_s
    try:
        with client.stream(method, url, timeout=timeout_s, **kwargs) as resp:
            resp.raise_for_status()
            chunks: list[bytes] = []
            for chunk in resp.iter_bytes():
                chunks.append(chunk)
                if clock() > deadline:
                    raise FeedError(f"{method} {url}: total deadline {timeout_s}s passed")
        return json.loads(b"".join(chunks))
    except (httpx.HTTPError, ValueError) as exc:
        raise FeedError(f"{method} {url}: {type(exc).__name__}") from exc
