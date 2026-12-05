"""Record schema (R5, R6, spec 7.4): one message type, `k` = Record kind, short JSON keys.

Every encoded record is under 1024 bytes (no HCS chunks). Lane 1 owns this file; a change
after ticket 1a needs its own lane 1 ticket. HcsLog (LIVE) and JsonlLog (PAPER) write the
bytes this module makes, so both logs carry the same bytes.

Field keys (R51): v t ph m k mc ref f u d b a s q why cl oid tx tk tkn rh st cz rv,
plus id (UAID short ref, R48), code, lat, sp, sxg, src1, tsl, rid, rph, ev (the scheduled event that widened a quote, ticket 20), and ri (run ref, last 8 hex
of the run id; `config` also carries the full `run`); `state` adds fr to cz who. R130: `ref` holds the used
references and `rj` the Rejected ones (record_ref form, 3 in total), `rn` their full count, and `rh` one flat
list [venue, *ref, *rj] of 8-hex rule-text hash prefixes (pricer.record_extras builds them).
None values are left out. why, cl and code are cut on their encoded form (json escapes count, control
characters become spaces) at a character boundary; a cut cl ends with "..." inside its limit (R130, M2, L1).
"""

from __future__ import annotations

import hashlib
import json
import re
import typing
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from mercatrix.domain import EVENT_NAME_MAX, Decision, Micros, Prob, RecordKind, StateChange

if TYPE_CHECKING:
    from mercatrix.policy import Policy

SCHEMA_VERSION = 1
MAX_RECORD_BYTES = 1024  # an encoded record must be strictly smaller
RECORD_KINDS: frozenset[str] = frozenset(typing.get_args(RecordKind))
WHY_MAX_BYTES = 120
EV_FIELD_OVERHEAD = 7  # bytes around the name in `"ev":"<name>",`
CL_MAX_BYTES = 120  # R130 (Q-09-4 D2): the full clause stays in identity_result and rule_text
CODE_MAX_BYTES = 40


class UnknownRecordKind(ValueError):
    pass


class RecordTooLarge(ValueError):
    pass


@dataclass(frozen=True)
class DecisionRecord:
    """A decoded record (for readers such as metrics). Keys as in the module docstring."""

    fields: dict[str, object]


@dataclass(frozen=True)
class ConfigRecord:  # k="config": full policy hash + config summary
    policy_hash: str
    run_id: str  # R112: UUIDv7 made at each start
    summary: dict[str, object]
    ens: str | None = None  # R136: the agent's ENS name (checked by `check_ens_name`), the HCS half of the two-way link


@dataclass(frozen=True)
class IdentityRecord:  # k="identity": HCS-14 Agent ID, once
    uaid: str


ENS_NAME_MAX_BYTES = 40  # R136 [I]: an ASCII name; a longer one fails closed at start, never cut
_ENS_NAME = re.compile(r"^[a-z0-9-]+(\.[a-z0-9-]+)+$")


def check_ens_name(name: str) -> str:
    """Raises ValueError unless `name` is a lower-case ASCII ENS name of at most 40 bytes."""
    if len(name) > ENS_NAME_MAX_BYTES or not name.isascii() or not _ENS_NAME.fullmatch(name):
        raise ValueError(f"ens name must be a lower-case ASCII name of at most {ENS_NAME_MAX_BYTES} bytes")
    return name


RecordFields = Decision | StateChange | ConfigRecord | IdentityRecord


def encode_fields(fields: Mapping[str, object]) -> bytes:
    """The one encoder: checks the kind and the size. Raises UnknownRecordKind, RecordTooLarge."""
    k = fields.get("k")
    if not isinstance(k, str) or k not in RECORD_KINDS:
        raise UnknownRecordKind("record kind must be one of the 9 Record kinds")
    clean = {key: v for key, v in fields.items() if v is not None}
    out = json.dumps(clean, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode()
    if len(out) >= MAX_RECORD_BYTES:
        raise RecordTooLarge(f"record kind {k} encodes to {len(out)} bytes (limit < {MAX_RECORD_BYTES})")
    return out


def uaid_ref(uaid: str) -> str:
    """R48 (Q-01a-1 A): the short Agent ID ref on every record but `identity`: first 8 hex of
    sha256(UAID). A reader checks it against the full UAID in the `identity` record."""
    return hashlib.sha256(uaid.encode("utf-8")).hexdigest()[:8]


def run_ref(run_id: str) -> str:
    """R112 (Q-01a-2): `ri`, the one run join key = last 8 hex (random bits) of the UUIDv7 run id."""
    return run_id.replace("-", "")[-8:]


def cut_bytes(text: str | None, limit: int) -> str | None:
    """Cut text to at most `limit` UTF-8 bytes, at a character boundary."""
    if text is None:
        return None
    raw = text.encode("utf-8")
    if len(raw) <= limit:
        return text
    return raw[:limit].decode("utf-8", errors="ignore")


CUT_MARK = "..."  # ASCII suffix on a cut clause, counted inside CL_MAX_BYTES


_CONTROL = re.compile(r"[\x00-\x1f\x7f]")


def encoded_len(text: str) -> int:
    """Bytes the record encoder writes for a string value (same json settings as encode_fields: ensure_ascii
    False, so non-ASCII costs its UTF-8 bytes and a quote or backslash costs 2), without the two quotes."""
    return len(json.dumps(text, ensure_ascii=False).encode("utf-8")) - 2


def cut_encoded(text: str | None, limit: int, mark: str = "") -> str | None:
    """M2: cap a text on its ENCODED form. Control characters become one space first; a text whose encoded
    form fits stays as it is; else whole characters are kept while their encoded bytes plus the ASCII `mark`
    fit in `limit`."""
    if text is None:
        return None
    clean = _CONTROL.sub(" ", text)
    if encoded_len(clean) <= limit:
        return clean
    room, used, kept = limit - len(mark), 0, []
    for ch in clean:
        n = encoded_len(ch)
        if used + n > room:
            break
        kept.append(ch)
        used += n
    return "".join(kept) + mark


def cut_clause(text: str | None) -> str | None:
    """R130 (Q-09-4 D2) and M2: a clause whose encoded form is over CL_MAX_BYTES is cut on a character boundary
    and ends with CUT_MARK inside the limit; a shorter one stays unchanged (control characters become spaces).
    The full clause stays in the identity_result and rule_text Store events."""
    return cut_encoded(text, CL_MAX_BYTES, CUT_MARK)


def cents(p: Prob | None) -> float | None:
    return None if p is None else round(p * 100, 1)


def micros_cents(m: Micros | None) -> float | None:
    return None if m is None else round(m / 10_000, 1)


def iso_utc(t: datetime) -> str:
    if t.tzinfo is None:
        raise ValueError("record time must be timezone-aware")
    return t.astimezone(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


def config_summary(p: Policy) -> dict[str, object]:
    """The short Policy summary in the `config` record (the full hash covers every field)."""
    return {
        "mode": p.mode,
        "cap": p.capital_cap_usd,
        "unit": p.unit_usd,
        "inv": p.max_inventory_usd_per_market,
        "sls": p.session_loss_stop_usd,
        "dls": p.daily_loss_stop_usd,
        "dmin": p.delta_min,
        "tick": p.tick_s,
        "stale": p.stale_reference_s,
        "trips": p.breaker_trips_to_halt,
        "take": p.take_live,
        "llm": p.llm_cap_agent_usd,
        "seed": list(p.seed_accounts),
        "prism": p.prism_contract_id,
        "usdc": p.usdc_token_id,
        # R126 stale window per venue (s); R54 EWMA sigma0, half-life (s), floor
        "sw": {
            "deribit": p.stale_deribit_s,
            "polymarket": p.stale_polymarket_s,
            "saucerswap": p.stale_saucerswap_s,
            "chainlink": p.stale_chainlink_s,
        },
        "ewma": {"s0": p.ewma_sigma0, "hl": p.ewma_half_life_s, "fl": p.ewma_floor},
        # R133 pricer fields: sigma_F floor, u age rate, sigma_F half-life, basis u, one-source u, weight floor
        "pr": {"sf": p.sigma_f_floor, "ar": p.u_age_rate_min, "hl": p.sigma_f_half_life_s,
               "ab": p.adjustable_basis_u, "s1": p.one_source_u, "wf": p.u_weight_floor},
    }


def _decision_fields(d: Decision, uaid: str) -> dict[str, object]:
    why_max = WHY_MAX_BYTES if d.event is None else WHY_MAX_BYTES - EV_FIELD_OVERHEAD - encoded_len(d.event)
    f: dict[str, object] = {
        "k": d.kind.value,
        "m": d.market,
        "id": uaid_ref(uaid),
        "code": cut_encoded(d.code, CODE_MAX_BYTES),  # L1: on the encoded form, like cl and why
        "why": cut_encoded(d.reason, why_max),  # with `ev` set, `why` gives up the bytes `ev` takes (R6)
        "cl": cut_clause(d.clause),
        "mc": d.match.value if d.match is not None else None,
        "f": cents(d.fair),
        "u": cents(d.u),
        "d": cents(d.delta),
        "rid": d.reprice_id,
        "rph": d.reprice_phase,
    }
    if d.event is not None:
        f["ev"] = cut_encoded(d.event, EVENT_NAME_MAX)  # ticket 20: a scheduled event widened this quote
    if d.quote is not None:
        f["b"] = micros_cents(d.quote.bid)
        f["a"] = micros_cents(d.quote.ask)
        f["s"] = round(d.quote.size, 2)
    if d.take is not None:
        sp = d.take.staleness
        f["tk"] = {
            "id": d.take.target,
            "age": int(sp.age.total_seconds()),
            "ff": cents(sp.fair_at_first_seen),
            "p": micros_cents(d.take.price),
        }
        f["tkn"] = sp.age_source
        f["sp"] = sp.result
        f["sxg"] = round(sp.size_x_gap_usd, 2)
    return f


def encode(r: RecordFields, policy_hash_hex: str, uaid: str, extras: dict[str, object]) -> bytes:
    """Build the record fields from the type (k comes from the type) and encode them.

    `extras` carries the fields the type does not hold (t, ri, ref, q, oid, tx, rh, st, cz, rv,
    lat, tsl, src1, rj, rn). Extras may not set a field the type sets. Raises RecordTooLarge.
    """
    if isinstance(r, Decision):
        core = _decision_fields(r, uaid)
        default_t: datetime | None = None
    elif isinstance(r, StateChange):
        core = {
            "k": "state",
            "fr": r.old.value,
            "to": r.new.value,
            "cz": r.cause,
            "who": r.who,
            "why": cut_encoded(r.detail, WHY_MAX_BYTES),
            "id": uaid_ref(uaid),
        }
        default_t = r.at
    elif isinstance(r, ConfigRecord):
        core = {"k": "config", "run": r.run_id, "ri": run_ref(r.run_id), "cfg": r.summary, "id": uaid_ref(uaid)}
        if r.ens is not None:
            core["ens"] = check_ens_name(r.ens)
        default_t = None
    elif isinstance(r, IdentityRecord):
        core = {"k": "identity", "id": r.uaid}  # the one record with the full UAID
        default_t = None
    else:
        raise UnknownRecordKind("unknown record type")

    core["v"] = SCHEMA_VERSION
    # config holds the full Policy hash; every other record its first 8 hex.
    core["ph"] = r.policy_hash if isinstance(r, ConfigRecord) else policy_hash_hex[:8]

    clash = sorted(set(extras) & set(core))
    if clash:
        raise ValueError(f"extras may not set core record fields: {clash}")
    merged: dict[str, object] = {**core, **extras}
    rv = merged.get("rv")
    if isinstance(rv, dict) and isinstance(rv.get("c"), str):
        merged["rv"] = {**rv, "c": cut_encoded(rv["c"], CODE_MAX_BYTES)}  # model output: encoded form
    t = merged.get("t", default_t)
    if t is None:
        t = datetime.now(UTC)
    merged["t"] = iso_utc(t) if isinstance(t, datetime) else t
    return encode_fields(merged)


def decode(raw: bytes) -> DecisionRecord:
    fields = json.loads(raw)
    if not isinstance(fields, dict) or fields.get("k") not in RECORD_KINDS:
        raise UnknownRecordKind("not a Mercatrix record")
    return DecisionRecord(fields=fields)
