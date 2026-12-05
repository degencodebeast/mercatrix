#!/usr/bin/env python3
"""Recompute the Mercatrix HCS-14 Agent ID (UAID) from the agent's Hedera account, with the standard library only.

    python scripts/recompute_uaid.py 0.0.123456 --network testnet

The value must equal the `identity` record on the HCS topic and `mercatrix.hcslog.compute_uaid`. The id part is
Base58(SHA-384(canonical JSON of registry, name, version, protocol, nativeId, skills; sorted keys)); the
parameters follow the HCS-14 order uid, registry, proto, nativeId.
"""

from __future__ import annotations

import argparse
import hashlib
import json

BASE58 = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"
REGISTRY, NAME, VERSION, PROTOCOL, SKILLS = "self", "mercatrix", "1.0.0", "hybrid", [9, 10]


def uaid(account_id: str, network: str) -> str:
    native = f"hedera:{network}:{account_id}"
    canonical = json.dumps(
        {"registry": REGISTRY, "name": NAME, "version": VERSION, "protocol": PROTOCOL, "nativeId": native,
         "skills": sorted(SKILLS)},
        sort_keys=True, separators=(",", ":"),
    )
    digest = hashlib.sha384(canonical.encode("utf-8")).digest()
    n, out = int.from_bytes(digest, "big"), ""
    while n:
        n, r = divmod(n, 58)
        out = BASE58[r] + out
    out = "1" * (len(digest) - len(digest.lstrip(b"\x00"))) + out
    return f"uaid:aid:{out};uid=0;registry={REGISTRY};proto={PROTOCOL};nativeId={native}"


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("account_id", help="the agent's Hedera account, e.g. 0.0.123456")
    ap.add_argument("--network", choices=["mainnet", "testnet"], default="mainnet")
    args = ap.parse_args()
    print(uaid(args.account_id, args.network))


if __name__ == "__main__":
    main()
