"""Ticket 36: three region refusals (grpc-status 7) in a row halt the agent; nothing else counts."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import httpx
from test_executor import quote, rig
from venue_fakes import OWN_ACCOUNT

from mercatrix.venue import prism_wire as w
from mercatrix.venue.endpoints import PRISM_BASE_URL
from mercatrix.venue.fake import FakeOrderWire
from mercatrix.venue.prism_orders import PrismOrdersClient

REGION = "this service is not available in your region"


def _client(replies: list[Any]) -> PrismOrdersClient:
    it = iter(replies)

    def h(req: httpx.Request) -> httpx.Response:
        x = next(it)
        if isinstance(x, httpx.Response):
            return x
        return httpx.Response(200, content=w.grpc_body(b"", status=x[0], message=x[1]))

    return PrismOrdersClient(httpx.Client(base_url=PRISM_BASE_URL, transport=httpx.MockTransport(h)),
                             FakeOrderWire(), None, OWN_ACCOUNT, "0x" + "1" * 40)


def _run(tmp_path: Path, replies: list[Any]) -> tuple[Any, list[str]]:
    r = rig(tmp_path)
    r.ex.orders = _client(replies)  # type: ignore[assignment]
    halts: list[tuple[str, str]] = []
    for _ in replies:
        r.ex.apply(quote(330_000, None))
        halts += r.ex.take_halts()
    return r, [f"{c}: {d}" for c, d in halts]


def test_three_in_a_row_halt_once_with_one_line(tmp_path: Path, no_network: None) -> None:
    r, halts = _run(tmp_path, [(7, REGION)] * 3)
    assert len(halts) == 1 and halts[0].startswith("region_blocked: Prism refused 3 orders in a row")
    assert sum(ln.startswith("HALTED") for ln in r.ex.take_place_lines()) == 1
    r.ex.apply(quote(330_000, None))  # a 4th: the halt is the agent's job; the count is not repeated
    assert r.ex.take_halts() == []


def test_two_then_an_accept_does_not_halt_and_resets(tmp_path: Path, no_network: None) -> None:
    ok = httpx.Response(200, content=w.grpc_body(w.encode_std("ok")))
    _, halts = _run(tmp_path, [(7, REGION), (7, REGION), ok, (7, REGION), (7, REGION)])
    assert halts == []


def test_other_codes_do_not_count_and_reset(tmp_path: Path, no_network: None) -> None:
    _, halts = _run(tmp_path, [(7, REGION), (7, REGION), (3, "bad price"), (7, REGION)])
    assert halts == []
    _, halts = _run(tmp_path / "b" if (tmp_path / "b").mkdir() is None else tmp_path,
                    [httpx.Response(400)] * 3 + [(7, "permission denied")] * 3 + [(5, REGION)] * 3)
    assert halts == []


def test_the_reason_holds_no_secret(tmp_path: Path, no_network: None) -> None:
    _, halts = _run(tmp_path, [(7, REGION + " Bearer abc.def.ghi " + "ab12" * 16)] * 3)
    assert len(halts) == 1 and "Bearer" not in halts[0] and "ab12ab12" not in halts[0] and "abc.def" not in halts[0]
