"""One place that turns every HTTP or parse failure into FeedError, with a hard timeout."""

from __future__ import annotations

from typing import Any

import httpx

from mercatrix.feeds.hub import FeedError


def request_json(
    client: httpx.Client, method: str, url: str, timeout_s: float, **kwargs: Any
) -> Any:
    try:
        resp = client.request(method, url, timeout=timeout_s, **kwargs)
        resp.raise_for_status()
        return resp.json()
    except (httpx.HTTPError, ValueError) as exc:
        raise FeedError(f"{method} {url}: {type(exc).__name__}") from exc
