#!/usr/bin/env python3
"""Recompute the Mercatrix HCS-14 Agent ID (UAID) from the agent's Hedera account, with the standard library only.

    python scripts/recompute_uaid.py 0.0.123456 --network testnet

The value must equal the `identity` record on the HCS topic and `mercatrix.hcslog.compute_uaid`. The id part is
Base58(SHA-384(JSON of skills, name, nativeId, protocol, registry, version in that fixed key order, the order of the HCS-14 SDK)); the
parameters follow the HCS-14 order uid, registry, proto, nativeId.
"""

from __future__ import annotations

import argparse
import hashlib
import json

BASE58 = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"
REGISTRY, NAME, VERSION, PROTOCOL, SKILLS = "self", "mercatrix", "1.0.0", "hybrid", [9, 10]


def uaid_aid(registry: str, name: str, version: str, protocol: str, native_id: str, skills: list[int],
             uid: str = "0", proto: str | None = None) -> str:
    d = {"skills": sorted(skills), "name": name.strip(), "nativeId": native_id.strip(),
         "protocol": protocol.strip().lower(), "registry": registry.strip().lower(), "version": version.strip()}
    digest = hashlib.sha384(json.dumps(d, separators=(",", ":"), ensure_ascii=False).encode("utf-8")).digest()
    n, out = int.from_bytes(digest, "big"), ""
    while n:
        n, r = divmod(n, 58)
        out = BASE58[r] + out
    out = "1" * (len(digest) - len(digest.lstrip(b"\x00"))) + out
    params = [("uid", uid), ("registry", d["registry"])] + ([("proto", proto)] if proto else [])
    params.append(("nativeId", d["nativeId"]))
    return f"uaid:aid:{out};" + ";".join(f"{k}={v}" for k, v in params)


def uaid(account_id: str, network: str) -> str:
    return uaid_aid(REGISTRY, NAME, VERSION, PROTOCOL, f"hedera:{network}:{account_id}", SKILLS, proto=PROTOCOL)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("account_id", help="the agent's Hedera account, e.g. 0.0.123456")
    ap.add_argument("--network", choices=["mainnet", "testnet"], default="mainnet")
    args = ap.parse_args()
    print(uaid(args.account_id, args.network))


if __name__ == "__main__":
    main()
