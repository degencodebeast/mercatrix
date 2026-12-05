"""Ticket 03w: the real Prism order wire (R115, R123) against the fact sheet's throwaway-key test vector, byte for
byte, plus the signer's two off-chain kinds, the two-step cancel and the NO-position decode."""

from __future__ import annotations

import base64
from pathlib import Path

import pytest
from wire_vectors import (
    ACCOUNT,
    ALLOW,
    CANCEL_CALLDATA_HEX,
    CANCEL_TEXT,
    CLOCK_NOW,
    CONTRACT_HEX,
    DEADLINE,
    EVM_ADDRESS,
    KNOWN_SIGNATURE_B64,
    LOGIN_CHALLENGE,
    LOGIN_TEXT,
    MARKET,
    ORDER_MESSAGE_HEX,
    ORDER_TEXT,
    PUBLIC_KEY_HEX,
    STRUCT_HASH,
    TX,
    TYPE_HASH,
    D,
    N,
    b64d,
    private_key,
    vector_signer,
)

from mercatrix.domain import IntentId, MarketId, Usd
from mercatrix.venue import prism_sig as ps
from mercatrix.venue.chain import cancel_authorization_params
from mercatrix.venue.prism_order_wire import PrismOrderWire
from mercatrix.venue.signer import SignRefused, SignRequest

AUTH = ps.OrderAuth(
    version=2, chain_id=295, verifying_contract=CONTRACT_HEX, signer=EVM_ADDRESS, market_id=MARKET, tx_id=TX,
    side=0, action=0, limit_yes_price=10_000, qty_shares=100_000_000, collateral_cap=1_000_000, deadline=DEADLINE,
)


# --- the vector: byte for byte ------------------------------------------------------------------


def test_throwaway_key_matches_fact_sheet() -> None:
    k = private_key()
    pub = k.public_key()
    assert pub.to_string_ecdsa() == PUBLIC_KEY_HEX
    assert pub.to_evm_address().to_string().removeprefix("0x").lower() == EVM_ADDRESS
    assert 0 < D < N


def test_wire_encoding_matches_fact_sheet_vector() -> None:
    """The encoder reproduces the fact sheet: type hash, struct hash, text, full message, cancel text and calldata,
    login text."""
    assert ps.keccak256(ps.ORDER_TYPE.encode()).hex() == TYPE_HASH
    words = ps.order_words(AUTH)
    assert len(words) == 12 * 32
    assert ps.struct_hash(words).hex() == STRUCT_HASH
    assert ps.signing_text(ps.struct_hash(words)).decode() == ORDER_TEXT
    assert ps.order_message(words).hex() == ORDER_MESSAGE_HEX
    assert ps.signing_text(ps.keccak256(TX.encode())).decode() == CANCEL_TEXT
    assert ps.cancel_message(TX) == ps.hedera_message(CANCEL_TEXT.encode())
    assert cancel_authorization_params(IntentId(TX)).hex() == CANCEL_CALLDATA_HEX
    assert ps.signing_text(ps.keccak256(LOGIN_CHALLENGE.encode())).decode() == LOGIN_TEXT
    assert ps.login_message(LOGIN_CHALLENGE) == ps.hedera_message(LOGIN_TEXT.encode())


def test_hedera_message_prefix_and_length() -> None:
    m = ps.hedera_message(b"x" * 44)
    assert m == b"\x19Hedera Signed Message:\n44" + b"x" * 44


def _verifies_low_s(sig: bytes, message: bytes) -> None:
    assert len(sig) == 64
    assert int.from_bytes(sig[32:], "big") <= N // 2
    private_key().public_key().verify_ecdsa(sig, message)  # over keccak256(message); raises when invalid


def test_known_fact_sheet_signature_verifies() -> None:
    """The fact sheet's own signature verifies under our verifier: the digest convention is the same."""
    _verifies_low_s(b64d(KNOWN_SIGNATURE_B64), bytes.fromhex(ORDER_MESSAGE_HEX))


def test_signer_order_signature_verifies_and_is_low_s() -> None:
    s = vector_signer()
    message = bytes.fromhex(ORDER_MESSAGE_HEX)
    for _ in range(40):  # signatures are randomized: every one must verify and be low-S
        sig = s.sign(SignRequest("prism_order_intent", CONTRACT_HEX, ps.order_words(AUTH), None))
        _verifies_low_s(sig, message)


def test_signer_login_and_cancel_signatures_verify() -> None:
    s = vector_signer()
    for _ in range(20):
        _verifies_low_s(s.sign(SignRequest("prism_login_challenge", "prism", LOGIN_CHALLENGE.encode(), None)),
                        ps.login_message(LOGIN_CHALLENGE))
        _verifies_low_s(s.sign(SignRequest("prism_cancel_intent", "prism", TX.encode(), None)),
                        ps.cancel_message(TX))


def test_long_zero_address_of_prism_contract() -> None:
    assert ps.long_zero_address("0.0.10942279") == CONTRACT_HEX


def test_low_s_normalizes_a_high_s_signature() -> None:
    r = (123).to_bytes(32, "big")
    high = r + (N - 5).to_bytes(32, "big")
    assert ps.low_s(high) == r + (5).to_bytes(32, "big")
    assert ps.low_s(r + (5).to_bytes(32, "big")) == r + (5).to_bytes(32, "big")


# --- signer kinds: positive and refusal per kind (R9) -------------------------------------------


def _order_req(**over: int | str) -> SignRequest:
    fields = {**AUTH.__dict__, **over}
    return SignRequest("prism_order_intent", CONTRACT_HEX, ps.order_words(ps.OrderAuth(**fields)), None)  # type: ignore[arg-type]


@pytest.mark.parametrize(("over", "why"), [
    ({"version": 3}, "version"),
    ({"chain_id": 296}, "chain"),
    ({"verifying_contract": "0" * 38 + "ff"}, "contract"),
    ({"signer": "1" * 40}, "signer"),
    ({"action": 1}, "action"),
    ({"side": 2}, "side"),
    ({"limit_yes_price": 0}, "price"),
    ({"limit_yes_price": 1_000_000}, "price"),
    ({"qty_shares": 0}, "quantity"),
    ({"collateral_cap": 0}, "collateral"),
    ({"collateral_cap": 4_000_001}, "collateral"),  # above the capital cap USD 4
    ({"deadline": CLOCK_NOW}, "deadline"),
    ({"deadline": CLOCK_NOW + 3_601}, "deadline"),
    ({"market_id": "00000000-0000-0000-0000-000000000000"}, "market"),
])
def test_order_kind_refuses_each_bad_field(over: dict[str, int | str], why: str) -> None:
    with pytest.raises(SignRefused, match=why):
        vector_signer().check(_order_req(**over))


def test_order_kind_positive_for_no_side_and_refuses_shape_errors() -> None:
    vector_signer().check(_order_req(side=1, limit_yes_price=900_000))  # NO, same checks
    s = vector_signer()
    with pytest.raises(SignRefused, match="length"):
        s.check(SignRequest("prism_order_intent", CONTRACT_HEX, ps.order_words(AUTH)[:-1], None))
    with pytest.raises(SignRefused, match="target"):
        s.check(SignRequest("prism_order_intent", "1" * 40, ps.order_words(AUTH), None))
    with pytest.raises(SignRefused, match="amount"):
        s.check(SignRequest("prism_order_intent", CONTRACT_HEX, ps.order_words(AUTH), Usd(1.0)))
    with pytest.raises(SignRefused, match="word"):  # a 32-byte word with a high byte set is not a clean integer
        s.check(SignRequest("prism_order_intent", CONTRACT_HEX, b"\x01" + ps.order_words(AUTH)[1:], None))


def test_order_kind_refuses_wrong_key_type() -> None:
    from hiero_sdk_python import PrivateKey

    from mercatrix.secrets import Secrets
    from mercatrix.venue.signer import AllowlistSigner

    ed = PrivateKey.generate("ed25519")
    s = AllowlistSigner(Secrets(role="agent", hedera_operator_key=ed.to_string_der()), dict(ALLOW), Usd(4.0),
                        account_id=ACCOUNT, clock=lambda: float(CLOCK_NOW))
    for req in (_order_req(), SignRequest("prism_cancel_intent", "prism", TX.encode(), None),
                SignRequest("prism_login_challenge", "prism", b"123", None)):
        with pytest.raises(SignRefused, match="ECDSA"):
            s.sign(req)


def test_kinds_not_on_the_allowlist_are_refused() -> None:
    from mercatrix.secrets import Secrets
    from mercatrix.venue.signer import AllowlistSigner

    s = AllowlistSigner(Secrets(role="agent", hedera_operator_key=f"{D:064x}"), {"prism_login_challenge": "prism"},
                        Usd(4.0), key_type="ECDSA_SECP256K1", account_id=ACCOUNT)
    with pytest.raises(SignRefused, match="allowlist"):
        s.sign(_order_req())
    with pytest.raises(SignRefused, match="allowlist"):
        s.sign(SignRequest("prism_cancel_intent", "prism", TX.encode(), None))


def test_cancel_kind_checks() -> None:
    s = vector_signer()
    s.check(SignRequest("prism_cancel_intent", "prism", TX.encode(), None))
    for bad in (b"not-a-uuid", TX.replace("7000", "7A00").upper().encode(), TX.replace("-", "").encode(), b"", TX.encode() + b"\n"):
        with pytest.raises(SignRefused, match="tx_id"):
            s.check(SignRequest("prism_cancel_intent", "prism", bad, None))
    with pytest.raises(SignRefused, match="target"):
        s.check(SignRequest("prism_cancel_intent", "other", TX.encode(), None))


def test_login_kind_checks_and_each_kind_refuses_the_others_shape() -> None:
    """Order (struct words), cancel (UUID text), login (digits) and the EIP-712 shape of the later ens_consent
    kind never pass for each other."""
    s = vector_signer()
    s.check(SignRequest("prism_login_challenge", "prism", LOGIN_CHALLENGE.encode(), None))
    eip712 = b"\x19\x01" + bytes(range(64))  # a typed-data digest preimage
    words = ps.order_words(AUTH)
    for kind, target in (("prism_login_challenge", "prism"), ("prism_cancel_intent", "prism")):
        for body in (eip712, words):
            with pytest.raises(SignRefused):
                s.check(SignRequest(kind, target, body, None))  # type: ignore[arg-type]
    for body in (eip712, TX.encode(), LOGIN_CHALLENGE.encode()):
        with pytest.raises(SignRefused):
            s.check(SignRequest("prism_order_intent", CONTRACT_HEX, body, None))
    with pytest.raises(SignRefused, match="allowlist"):
        s.check(SignRequest("ens_consent", "ens", eip712, None))  # type: ignore[arg-type]


# --- the wire encoders: field numbers and types from the fact sheet -----------------------------


def _wire() -> PrismOrderWire:
    return PrismOrderWire(vector_signer(), CONTRACT_HEX, clock=lambda: float(CLOCK_NOW), ttl_s=DEADLINE - CLOCK_NOW)


def _place_fields(**over: object) -> object:
    from mercatrix.venue import prism_wire as w

    base = {"tx_id": TX, "market_id": MARKET, "side": 0, "action": 0, "limit_yes_price": 10_000,
            "qty_shares": 100_000_000, "account_id": ACCOUNT, "evm_address": EVM_ADDRESS, "net": "mainnet"}
    return w.PlaceFields(**{**base, **over})  # type: ignore[arg-type]


def test_place_request_fields_match_fact_sheet_table() -> None:
    from mercatrix.venue import prism_wire as w
    from mercatrix.venue.prism_order_wire import decode_place_request

    body = _wire().place_request(_place_fields())
    got = {num: v for num, v in w.fields(body)}
    assert got[1] == TX.encode() and got[2] == b"mainnet" and got[3] == MARKET.encode()
    assert got[5] == ACCOUNT.encode() and got[9] == PUBLIC_KEY_HEX.encode() and got[10] == EVM_ADDRESS.encode()
    assert (got[11], got[13]) == (2, 295)
    assert (got.get(15, 0), got.get(16, 0)) == (0, 0)  # proto3 leaves a zero (YES, BUY) out of the bytes
    assert got[14] == CONTRACT_HEX.encode()
    assert (got[17], got[18], got[19], got[20]) == (10_000, 100_000_000, 1_000_000, DEADLINE)
    assert set(got) == {1, 2, 3, 5, 8, 9, 10, 11, 13, 14, 17, 18, 19, 20}  # 4, 6, 7, 12 never sent
    sig = base64.b64decode(got[8], validate=True)  # type: ignore[arg-type]
    assert len(got[8]) == 88 and len(sig) == 64  # type: ignore[arg-type]
    _verifies_low_s(sig, bytes.fromhex(ORDER_MESSAGE_HEX))
    r = decode_place_request(body)
    assert (r.tx_id, r.market_id, r.limit_yes_price, r.qty_shares, r.collateral_cap, r.deadline) == (
        TX, MARKET, 10_000, 100_000_000, 1_000_000, DEADLINE)


def test_place_collateral_cap_is_paid_amount_rounded_up() -> None:
    from mercatrix.venue.prism_order_wire import decode_place_request

    r = decode_place_request(_wire().place_request(_place_fields(side=1, limit_yes_price=600_000,
                                                                 qty_shares=1_666_666)))
    assert r.side == 1 and r.collateral_cap == -(-1_666_666 * 400_000 // 1_000_000)  # NO pays 1 - 0.6


def test_place_refuses_a_foreign_evm_address_before_signing() -> None:
    from mercatrix.venue.prism_wire import OrderNotSent

    with pytest.raises(OrderNotSent):
        _wire().place_request(_place_fields(evm_address="1" * 40))


def test_cancel_request_fields_match_fact_sheet() -> None:
    from mercatrix.venue import prism_wire as w
    from mercatrix.venue.prism_order_wire import decode_cancel_request

    body = _wire().cancel_request(w.CancelFields(market_id=MARKET, tx_id=TX, net="mainnet", account_id=ACCOUNT))
    got = {num: v for num, v in w.fields(body)}
    assert set(got) == {1, 2, 3, 4, 5, 6, 7}
    assert (got[1], got[2], got[3], got[4], got[6], got[7]) == (
        MARKET.encode(), TX.encode(), b"mainnet", ACCOUNT.encode(), PUBLIC_KEY_HEX.encode(), 2)
    _verifies_low_s(base64.b64decode(got[5], validate=True), ps.cancel_message(TX))  # type: ignore[arg-type]
    assert decode_cancel_request(body).tx_id == TX


def test_challenge_and_verify_request_fields() -> None:
    from mercatrix.venue import prism_wire as w
    from mercatrix.venue.prism_order_wire import decode_verify_request

    wire = _wire()
    ch = wire.challenge_request(ACCOUNT, "mainnet")
    assert dict(w.fields(ch)) == {1: ACCOUNT.encode(), 2: b"mainnet"}
    sig = vector_signer().sign(SignRequest("prism_login_challenge", "prism", LOGIN_CHALLENGE.encode(), None))
    v = wire.verify_request(LOGIN_CHALLENGE, sig, ACCOUNT, "mainnet")
    got = dict(w.fields(v))
    assert got[1] == base64.b64encode(sig) and got[2] == LOGIN_CHALLENGE.encode() and got[3] == ch
    assert decode_verify_request(v).challenge == LOGIN_CHALLENGE


# --- NO position (gate 03 money finding; Q-03w-E: not provable offline) -------------------------


def _no_fill_run(tmp_path: Path, no_field: int) -> tuple[list[tuple[str, str]], object, list[object]]:
    """A BUY_NO order on MARKET (the same id the portfolio uses) leaves the book while the venue reports a NO
    position of 2 shares in Position field `no_field`; the portfolio goes through the real decoder."""
    from ledger_helpers import at, bo, new_ledger, place, state_of

    from mercatrix.domain import Book, Portfolio
    from mercatrix.venue import prism_wire as w

    pos = w.enc_str(1, MARKET) + w.enc_int(no_field, 2_000_000)
    portfolio = w.decode_portfolio(w.grpc_body(w.enc_bytes(1, w.enc_str(1, MARKET) + w.enc_bytes(2, w.enc_bytes(1, pos)))))
    m = MarketId(MARKET)
    led, _ = new_ledger(tmp_path)
    place(led, "i-no", m, side="BUY_NO", price=300_000, size=2.0)
    order = bo("i-no", side="BUY_NO", price=300_000, size=2.0)
    led.reconcile({m: Book(m, (order,), at(5))}, Portfolio((), {}, True), at(5))  # baseline: no position yet
    problems: list[tuple[str, str]] = []
    for t in (15, 25):  # the order is gone from the book; the portfolio shows the NO position (or not)
        problems += list(led.reconcile({m: Book(m, (), at(t))}, portfolio, at(t)))
    return problems, state_of(led, "i-no"), list(led.fills())


def test_correct_no_field_records_the_fill(tmp_path: Path) -> None:
    """Control: with the NO shares in the assumed field (4) the gone order is a fill, with no HALT."""
    from mercatrix.domain import OrderState

    problems, state, fills = _no_fill_run(tmp_path, no_field=4)
    assert problems == [] and state == OrderState.FILLED and len(fills) == 1


def test_wrong_no_field_fails_closed(tmp_path: Path) -> None:
    """The NO-position field number (4) is [H]: no offline source proves it. If the real field differs, a NO fill
    reads as NO = 0. The ledger must then HALT (R128 reconcile_mismatch) and record no fill: no silent loss.
    The same run with the field the decoder reads is the control above."""
    from mercatrix.domain import OrderState

    problems, state, fills = _no_fill_run(tmp_path, no_field=5)  # the venue used another number
    assert [c for c, _ in problems] == ["reconcile_mismatch"] and "i-no" in problems[0][1]
    assert state != OrderState.FILLED and fills == []
