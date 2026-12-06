"""Builder commands for the ENS identity (R136, ticket 18). Run as `python -m mercatrix.ens_cli`.

Nothing here sends a transaction or calls a network. `text` and `consent` print the exact payloads (the record
values and the unsigned `setText` and `setData` calldata); the builder signs and sends them with their own tool.
`consent` signs only with `--sign` (a key use: the builder runs it, and writes the ACTIONS.log line first). It
prints the full typed data first, then only the signature, never the key. The signing path is the AllowlistSigner
`ens_consent` kind, so the same guard applies as in the agent.
"""

from __future__ import annotations

import argparse
import json
import sys
import time

from mercatrix import ens
from mercatrix.domain import Usd
from mercatrix.secrets import load_secrets
from mercatrix.venue import ens_sig
from mercatrix.venue.signer import AllowlistSigner, SignRequest


def _tx(key: str, value: str, calldata: bytes) -> dict[str, str]:
    return {"key": key, "value": value, "calldata": "0x" + calldata.hex()}


def _text(a: argparse.Namespace) -> int:
    facts = ens.AgentFacts(a.name, a.uaid, a.topic, a.policy_hash, a.config_ref, a.dashboard, a.description)
    node = ens_sig.namehash(a.name)
    txs = [_tx(k, v, ens.set_text_calldata(node, k, v)) for k, v in ens.text_records(facts).items()]
    print(json.dumps({"network": "sepolia", "to": a.resolver, "transactions": txs}, indent=2))
    return 0


def _consent(a: argparse.Namespace) -> int:
    node = ens_sig.namehash(a.name)
    td = ens_sig.consent_typed_data(node, ens_sig.HEDERA_CHAIN_ID, a.account_evm, a.expires_at)
    out: dict[str, object] = {"network": "sepolia", "to": a.resolver, "signed": False, "typed_data": td}
    if a.sign:
        try:
            secrets = load_secrets("kit", "LIVE")  # the operator key comes from the env var only
            signer = AllowlistSigner(secrets, {"ens_consent": a.name}, Usd(0.0), "ECDSA_SECP256K1",
                                     account_id=a.account_id, clock=lambda: float(a.now) if a.now else time.time())
            sig = signer.sign(SignRequest("ens_consent", a.name, ens_sig.typed_data_bytes(td), None))
        except Exception as e:  # noqa: BLE001 - any failure: print the reason, never key text
            print(f"not signed: {type(e).__name__}: {e}", file=sys.stderr)
            return 1
        recs = ens.owned_account_records(a.account_evm, ens_sig.HEDERA_CHAIN_ID, a.expires_at, sig)
        out["signed"] = True
        out["signature"] = "0x" + sig.hex()
        out["transactions"] = [{"key": k, "calldata": "0x" + ens.set_data_calldata(a.name, k, v).hex()}
                               for k, v in recs.items()]
    print(json.dumps(out, indent=2))
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="mercatrix.ens_cli", description=__doc__)
    sub = p.add_subparsers(dest="cmd", required=True)
    t = sub.add_parser("text", help="print the ENSIP-26 records and setText calldata (no key, no network)")
    for f in ("name", "uaid", "topic", "policy-hash", "config-ref", "dashboard", "description", "resolver"):
        t.add_argument(f"--{f}", required=True)
    t.set_defaults(fn=_text)
    c = sub.add_parser("consent", help="print the ENSIP-28 consent; with --sign, sign it and print setData calldata")
    for f in ("name", "account-evm", "account-id", "resolver"):
        c.add_argument(f"--{f}", required=True)
    c.add_argument("--expires-at", type=int, required=True)
    c.add_argument("--sign", action="store_true", help="KEY USE: reads HEDERA_OPERATOR_KEY from the env")
    c.add_argument("--now", type=int, default=0, help="test clock (unix seconds)")
    c.set_defaults(fn=_consent)
    a = p.parse_args(argv)
    return int(a.fn(a))


if __name__ == "__main__":
    raise SystemExit(main())
