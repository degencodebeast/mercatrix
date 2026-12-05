"""R5, R6: one record message type with 9 kinds, every record under 1024 bytes."""

from __future__ import annotations

import dataclasses
import hashlib
import json
import typing
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from conftest import PAPER_POLICY

from mercatrix.domain import (
    Decision,
    DecisionKind,
    IntentId,
    MarketId,
    MatchClass,
    Micros,
    Prob,
    QuotePair,
    RecordKind,
    StalenessProof,
    StateChange,
    TakeOrder,
    TradingState,
    Usd,
)
from mercatrix.policy import load_policy
from mercatrix.records import (
    CL_MAX_BYTES,
    CODE_MAX_BYTES,
    MAX_RECORD_BYTES,
    RECORD_KINDS,
    WHY_MAX_BYTES,
    ConfigRecord,
    IdentityRecord,
    RecordTooLarge,
    UnknownRecordKind,
    config_summary,
    encode,
    encode_fields,
    uaid_ref,
)

NINE = {"quote", "reprice", "hold", "refuse", "pull", "take", "state", "config", "identity"}
T0 = datetime(2026, 12, 5, 12, 0, 0, tzinfo=UTC)
HASH = "ab" * 32
# A long HCS-14 style UAID (longer than a real one), so the worst case has margin.
UAID = "uaid:aid:" + "Z" * 64 + ";uid=0;registry=hol;proto=hcs-10;nativeId=hedera:mainnet:0.0.10942344;x=" + "y" * 30
INTENT = "01a21f39-d771-70ef-944d-5abc2cf85d99"
TX = "0.0.10942344@1733400000.000000001"
RUN = "01a21f39-d771-70ef-944d-5abc2cf85d99"


def test_record_kinds() -> None:
    assert set(RECORD_KINDS) == NINE
    assert set(typing.get_args(RecordKind)) == NINE
    for k in NINE:
        out = json.loads(encode_fields({"v": 1, "k": k}))
        assert out["k"] == k
    for bad in ["status", "QUOTE", "Quote", "", "fill", "review", "quote ", None, 1]:
        with pytest.raises(UnknownRecordKind):
            encode_fields({"v": 1, "k": bad})
    with pytest.raises(UnknownRecordKind):
        encode_fields({"v": 1})


# Worst case per kind. Bounds, each with its reason:
# - why, cl, code: the encoder cuts them to 120, 160, 40 bytes; the texts here are longer and multi-byte.
# - oid, tx on a market record: at most 2 live own orders per market (one bid, one ask; a Reprice cancels
#   before it places, E7). On `state` leave_orders: at most 4 in total (capital cap USD 4 / unit USD 1).
# - ref: at most 3 Reference venues per market, short ids (sketch: `ref` short) of <= 32 chars.
# - UAID: longer than a real HCS-14 UAID (see UAID above); only the identity record carries it in full.
# Fields per kind follow the sketch: cl on Refuse/Pull (and Hold gates), tk/tkn/sp/sxg on Take and the
# venue_seed/take_path_off/check_mapping Holds, rv on Take, first Quote and a veto Hold, rid/rph on Reprice.
LONG_WHY = "\u00e9" * 400  # 2-byte chars, cut by bytes
LONG_CL = "a" + "\u2265\u20ac" * 200  # "≥" and "€" (3 bytes each); the cut falls inside a character
LONG_CODE = "c" * 200
REFS = ["deribit:" + "D" * 24, "polymarket:" + "P" * 21, "kalshi:" + "K" * 25]
assert all(len(r) == 32 for r in REFS)


def _proof() -> StalenessProof:
    return StalenessProof(
        first_seen=T0 - timedelta(days=9),
        age_source="first_seen",
        age=timedelta(days=9, seconds=86399),
        fair_at_first_seen=Prob(0.123456789),
        fair_now=Prob(0.987654321),
        order_price=Micros(990_000),
        result="unknown_seen_before_start",
        size_x_gap_usd=Usd(123.456789),
    )


def _take() -> TakeOrder:
    return TakeOrder(target=IntentId(INTENT), side="BUY_NO", price=Micros(990_000), size=Usd(1.0), staleness=_proof())


def _worst_decision(kind: DecisionKind) -> Decision:
    has_quote = kind in (DecisionKind.QUOTE, DecisionKind.REPRICE)
    has_take = kind in (DecisionKind.TAKE, DecisionKind.HOLD)
    has_clause = kind in (DecisionKind.REFUSE, DecisionKind.PULL, DecisionKind.HOLD)
    return Decision(
        market=MarketId(INTENT),
        kind=kind,
        code=LONG_CODE,
        reason=LONG_WHY,
        clause=LONG_CL if has_clause else None,
        match=MatchClass.NO_REFERENCE,
        fair=Prob(0.123456789),
        u=Prob(0.987654321),
        delta=Prob(0.555555555),
        quote=QuotePair(bid=Micros(10_000), ask=Micros(990_000), size=Usd(1.0)) if has_quote else None,
        take=_take() if has_take else None,
        reprice_id=IntentId(INTENT) if kind in (DecisionKind.REPRICE, DecisionKind.HOLD) else None,
        reprice_phase="cancel" if kind == DecisionKind.REPRICE else None,
    )


# R130: used refs under `ref`, Rejected ones under `rj` (cap 3 in total), `rn` the full count, `rh` one flat list
# [venue, *ref, *rj] of 8-hex hash prefixes. REFS are 32 chars: longer than any real record_ref (30).
COMMON = {"t": T0, "ri": "01a21f39", "ref": REFS[:1], "rj": REFS[1:], "rn": 99,
          "rh": ["0123abcd", "4567ef01", "89abcdef", "fedcba98"], "st": "REDUCING",
          "q": -3.99, "tsl": True, "src1": True, "cz": "resting_after_cancel_all"}
LAT = {"ack_ms": 999999, "cancel_ms": 999999}
RV = {"v": "hold", "c": "x" * 200}  # the encoder cuts rv.c like code
EXTRAS: dict[DecisionKind, dict[str, object]] = {
    DecisionKind.QUOTE: {**COMMON, "oid": [INTENT] * 2, "lat": LAT, "rv": RV},
    DecisionKind.REPRICE: {**COMMON, "oid": [INTENT] * 2, "tx": [TX] * 2, "lat": LAT},
    DecisionKind.HOLD: {**COMMON, "rv": RV},  # a veto Hold carries rv (R68, R69)
    DecisionKind.REFUSE: {**COMMON},
    DecisionKind.PULL: {**COMMON, "oid": [INTENT] * 2, "tx": [TX] * 2, "lat": LAT},
    DecisionKind.TAKE: {**COMMON, "oid": [INTENT], "tx": [TX], "rv": RV},
}


def _worst_extras() -> dict[str, object]:
    return dict(EXTRAS[DecisionKind.PULL])


def test_record_under_1024() -> None:
    sizes: dict[str, int] = {}
    for kind in DecisionKind:
        b = encode(_worst_decision(kind), HASH, UAID, dict(EXTRAS[kind]))
        sizes[kind.value] = len(b)
    sc = StateChange(
        old=TradingState.REDUCING,
        new=TradingState.HALTED,
        cause="resting_after_cancel_all",
        who="operator-cli",
        detail="d" * 500,
        at=T0,
    )
    sizes["state"] = len(encode(sc, HASH, UAID, {"ri": "01a21f39", "oid": [INTENT] * 4}))
    p, h = load_policy(str(PAPER_POLICY))
    cfg = ConfigRecord(policy_hash=h, run_id="01a21f39-d771-70ef-944d-5abc2cf85d99", summary=config_summary(p), ens="a" * 33 + ".eth" + "b" * 3)  # R136: a 40 B ens name
    sizes["config"] = len(encode(cfg, h, UAID, {"t": T0}))
    sizes["identity"] = len(encode(IdentityRecord(uaid=UAID), h, UAID, {"t": T0, "ri": "01a21f39"}))
    assert set(sizes) == NINE
    print(f"R6 worst-case sizes (B): {sizes}")  # R130 D2: the HOLD carries rid, 3 refs, cl at the cap
    for k, n in sizes.items():
        assert n < MAX_RECORD_BYTES, (k, n)
    # the kind in the bytes comes from the type
    assert json.loads(encode(sc, HASH, UAID, {}))["k"] == "state"
    # full UAID only in the identity record; every other record carries the short ref (R48)
    assert json.loads(encode(IdentityRecord(uaid=UAID), h, UAID, {}))["id"] == UAID
    assert json.loads(encode(sc, HASH, UAID, {}))["id"] == uaid_ref(UAID)
    assert json.loads(encode(cfg, h, UAID, {}))["id"] == uaid_ref(UAID)


def test_record_over_size_raises() -> None:
    with pytest.raises(RecordTooLarge):
        encode_fields({"v": 1, "k": "hold", "pad": "x" * 1024})
    extras = _worst_extras()
    extras["oid"] = [INTENT] * 40
    with pytest.raises(RecordTooLarge):
        encode(_worst_decision(DecisionKind.PULL), HASH, UAID, extras)


def test_record_extras_cannot_override_core_fields() -> None:
    for key in ("k", "v", "ph", "m", "id"):
        with pytest.raises(ValueError):
            encode(_worst_decision(DecisionKind.HOLD), HASH, UAID, {key: "x"})


def test_decision_record_fields() -> None:
    d = Decision(
        market=MarketId("m1"),
        kind=DecisionKind.QUOTE,
        code="quote_ok",
        reason="F 41.2c u 3.0c",
        clause=None,
        match=MatchClass.ADJUSTABLE,
        fair=Prob(0.412),
        u=Prob(0.03),
        delta=Prob(0.05),
        quote=QuotePair(bid=Micros(360_000), ask=Micros(470_000), size=Usd(1.0)),
        take=None,
    )
    r = json.loads(encode(d, HASH, UAID, {"t": T0, "ri": "01a21f39"}))
    assert r["v"] == 1
    assert r["k"] == "quote"
    assert r["m"] == "m1"
    assert r["ph"] == HASH[:8]
    assert r["id"] == uaid_ref(UAID) == hashlib.sha256(UAID.encode()).hexdigest()[:8]
    assert r["ri"] == "01a21f39"
    assert r["t"] == "2026-12-05T12:00:00Z"
    assert r["mc"] == "ADJUSTABLE"
    assert (r["f"], r["u"], r["d"]) == (41.2, 3.0, 5.0)
    assert (r["b"], r["a"], r["s"]) == (36.0, 47.0, 1.0)
    assert r["code"] == "quote_ok"
    assert "cl" not in r  # None fields are left out


def test_record_rv_code_cut() -> None:
    d = _worst_decision(DecisionKind.HOLD)
    r = json.loads(encode(d, HASH, UAID, {"t": T0, "rv": {"v": "hold", "c": "y" * 200}}))
    assert r["rv"] == {"v": "hold", "c": "y" * 40}


def test_config_record_carries_run_and_ri() -> None:
    p, h = load_policy(str(PAPER_POLICY))
    run = "01a21f39-d771-70ef-944d-5abc2cf85d99"
    r = json.loads(encode(ConfigRecord(policy_hash=h, run_id=run, summary=config_summary(p)), h, UAID, {"t": T0}))
    assert r["run"] == run
    assert r["ri"] == run.replace("-", "")[-8:] == "2cf85d99"


def test_config_record_lists_stale_windows_and_ewma(tmp_path: Path) -> None:
    """R54, R126: the config record shows the 4 stale windows and the 3 EWMA values as loaded."""
    p, h = load_policy(str(PAPER_POLICY))
    r = json.loads(encode(ConfigRecord(policy_hash=h, run_id=RUN, summary=config_summary(p)), h, UAID, {"t": T0}))
    cfg = r["cfg"]
    assert cfg["sw"] == {"deribit": p.stale_deribit_s, "polymarket": p.stale_polymarket_s,
                         "saucerswap": p.stale_saucerswap_s, "chainlink": p.stale_chainlink_s}
    assert cfg["ewma"] == {"s0": p.ewma_sigma0, "hl": p.ewma_half_life_s, "fl": p.ewma_floor}
    assert (cfg["sw"]["saucerswap"], cfg["ewma"]["s0"]) == (360.0, 0.7)


def test_config_record_worst_case_under_1024(tmp_path: Path) -> None:
    """R6: long float values in every numeric field and 4 long Seed accounts still encode < 1024 B."""
    p, h = load_policy(str(PAPER_POLICY))
    long_num = {f.name: 0.123456789012345 for f in dataclasses.fields(p)
                if isinstance(getattr(p, f.name), float) and not isinstance(getattr(p, f.name), bool)}
    worst = dataclasses.replace(p, **long_num, seed_accounts=("0.0.99999999999",) * 4,
                                prism_contract_id="0.0.99999999999", usdc_token_id="0.0.99999999999",
                                stale_resume_ticks=999999, breaker_trips_to_halt=999999)
    n = len(encode(ConfigRecord(policy_hash=h, run_id=RUN, summary=config_summary(worst)), h, UAID, {"t": T0}))
    print(f"R6 worst-case config record: {n} B")  # R133 adds the pricer fields
    assert n < MAX_RECORD_BYTES, n


def test_clause_cap_utf8() -> None:
    """R130 (Q-09-4 D2): `cl` is cut by bytes to 120 B on a UTF-8 character boundary, never mid-character; a cut
    ends with the ASCII suffix "..." counted inside the 120 B; a clause of 120 B or less stays unchanged."""
    assert CL_MAX_BYTES == 120

    def cl_of(clause: str) -> str:
        d = dataclasses.replace(_worst_decision(DecisionKind.HOLD), clause=clause)
        return str(json.loads(encode(d, HASH, UAID, {"t": T0}))["cl"])

    for same in ("x" * 120, "\u20ac" * 40, "a" * 118 + "\u00e9", "short clause"):
        assert cl_of(same) == same  # 120 B or less: unchanged, no suffix
    # boundary inside a multi-byte character: "a" + "≥€"... -> 117 B of room ends inside a 3-byte char
    cut = cl_of("a" + "\u2265\u20ac" * 100)
    assert cut == "a" + ("\u2265\u20ac" * 100)[:38] + "..."
    assert len(cut.encode("utf-8")) == 118
    for long in ("y" * 121, "\u20ac" * 41, "a" * 119 + "\u00e9" * 5, "\U0001f600" * 40, LONG_CL):
        out = cl_of(long)
        raw = out.encode("utf-8")
        assert len(raw) <= 120 and out.endswith("...") and long.startswith(out[:-3])
        assert len(raw) > 120 - 4 - 3 + 3  # at most one character short of the room
        raw[:-3].decode("utf-8")  # whole characters only


ESCAPE_HEAVY = ['"' * 200, "\\" * 200, "line\n" * 60, "\x01" * 200, "tab\there\r\n" * 30,
                'rule says "YES if \\"close\\" >= 60k"\n' * 10, "≥€\"\\" * 60, "\U0001f600\x02" * 50]


def _field_bytes(v: str) -> int:
    """Bytes the encoder writes for a string value (json, ensure_ascii=False), without the two quotes."""
    return len(json.dumps(v, ensure_ascii=False).encode("utf-8")) - 2


@pytest.mark.parametrize("text", ESCAPE_HEAVY, ids=[f"esc{i}" for i in range(len(ESCAPE_HEAVY))])
def test_clause_cap_counts_json_escapes(text: str) -> None:
    """M2: cl and why are capped on the ENCODED form (json escapes of quotes and backslashes count); control
    characters become one space before the cut; a cut clause ends with "..." inside its limit."""
    d = dataclasses.replace(_worst_decision(DecisionKind.HOLD), clause=text, reason=text)
    rec = json.loads(encode(d, HASH, UAID, {"t": T0}))
    for field, limit in (("cl", CL_MAX_BYTES), ("why", WHY_MAX_BYTES)):
        out = rec[field]
        assert _field_bytes(out) <= limit, (field, _field_bytes(out))
        assert not any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in out)
        clean = "".join(" " if ord(ch) < 0x20 or ord(ch) == 0x7F else ch for ch in text)
        body = out[:-3] if field == "cl" and out != clean else out
        assert clean.startswith(body)
        assert _field_bytes(body) > limit - 3 - 12 or body == clean  # at most one escaped character short
    assert rec["cl"].endswith("...")


@pytest.mark.parametrize("text", ESCAPE_HEAVY, ids=[f"esc{i}" for i in range(len(ESCAPE_HEAVY))])
def test_worst_hold_escape_heavy_under_1024(text: str) -> None:
    """R6 with M2: the worst HOLD (rid, take, rv, 3 refs, rh) with escape-heavy cl AND why stays < 1024 B."""
    d = dataclasses.replace(_worst_decision(DecisionKind.HOLD), clause=text, reason=text)
    n = len(encode(d, HASH, UAID, dict(EXTRAS[DecisionKind.HOLD])))
    print(f"escape-heavy worst HOLD {text[:6]!r}: {n} B")
    assert n < MAX_RECORD_BYTES


def test_code_cap_counts_json_escapes() -> None:
    """L1: `code` is capped on the encoded form like cl and why; the worst HOLD with escape-heavy code, why AND cl
    stays < 1024 B."""
    esc = '"\\\n\x01' * 100
    d = dataclasses.replace(_worst_decision(DecisionKind.HOLD), code=esc, reason=esc, clause=esc)
    raw = encode(d, HASH, UAID, dict(EXTRAS[DecisionKind.HOLD]))
    rec = json.loads(raw)
    assert _field_bytes(rec["code"]) <= CODE_MAX_BYTES
    assert not any(ord(ch) < 0x20 for ch in rec["code"])
    print(f"escape-heavy code+why+cl worst HOLD: {len(raw)} B")
    assert len(raw) < MAX_RECORD_BYTES


def test_rv_code_cap_counts_json_escapes() -> None:
    """rv.c comes from model output: capped on its encoded form like code; the worst HOLD with escape-heavy code,
    why, cl AND rv.c stays < 1024 B."""
    esc = '"\\\\\\n\\x01' * 100
    d = dataclasses.replace(_worst_decision(DecisionKind.HOLD), code=esc, reason=esc, clause=esc)
    raw = encode(d, HASH, UAID, {**EXTRAS[DecisionKind.HOLD], "rv": {"v": "hold", "c": esc}})
    rec = json.loads(raw)
    assert _field_bytes(rec["rv"]["c"]) <= CODE_MAX_BYTES and not any(ord(ch) < 0x20 for ch in rec["rv"]["c"])
    print(f"escape-heavy code+why+cl+rv.c worst HOLD: {len(raw)} B")
    assert len(raw) < MAX_RECORD_BYTES
