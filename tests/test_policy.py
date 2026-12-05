"""R3, R4: Policy file, its hash and its shipped values."""

from __future__ import annotations

import os
import re
import stat
import subprocess
import sys
from datetime import timedelta
from pathlib import Path

import pytest
from conftest import LIVE_POLICY, PAPER_POLICY, REPO_ROOT

from mercatrix.policy import POLICY_RULES, Policy, load_policy, numeric_policy_fields, policy_file_writable, policy_hash


def test_policy_hash_stable(no_network: None, tmp_path: Path) -> None:
    text = PAPER_POLICY.read_text()
    h1 = policy_hash(text)
    h2 = policy_hash(text)
    assert h1 == h2
    assert re.fullmatch(r"[0-9a-f]{64}", h1)
    # load_policy gives the same hash as policy_hash over the same bytes
    _, h3 = load_policy(str(PAPER_POLICY))
    assert h3 == h1
    # TOML layout (comments, key order) is not part of the hash: canonical JSON of the parsed file
    copy = tmp_path / "p.toml"
    lines = [ln for ln in text.splitlines() if not ln.lstrip().startswith("#")]
    copy.write_text("\n".join(reversed(lines)) + "\n")
    assert load_policy(str(copy))[1] == h1
    # the two shipped files differ only in mode, and their hashes differ
    assert load_policy(str(LIVE_POLICY))[1] != h1


def _every_value_line(text: str) -> list[tuple[int, str, str]]:
    out = []
    for i, ln in enumerate(text.splitlines()):
        m = re.match(r"^(\w+)\s*=\s*(.+?)\s*(#.*)?$", ln)
        if m:
            out.append((i, m.group(1), m.group(2)))
    return out


def _changed(value: str) -> str:
    if value in ("true", "false"):
        return "false" if value == "true" else "true"
    if value.startswith('"'):
        return '"PAPERX"' if value == '"PAPER"' else value[:-1] + 'x"'
    if value.startswith("["):
        return '["0.0.1"]'
    if "." in value:
        return repr(float(value) + 0.5)
    return str(int(value) + 1)


def test_policy_hash_changes_on_any_field() -> None:
    text = PAPER_POLICY.read_text()
    base = policy_hash(text)
    lines = text.splitlines()
    fields = _every_value_line(text)
    assert len(fields) == len(Policy.__dataclass_fields__)
    seen = set()
    for i, _key, value in fields:
        changed = lines.copy()
        changed[i] = changed[i].replace(value, _changed(value), 1)
        h = policy_hash("\n".join(changed))
        assert h != base
        assert h not in seen
        seen.add(h)


def test_policy_file_not_writable(tmp_path: Path) -> None:
    f = tmp_path / "policy.toml"
    f.write_text(PAPER_POLICY.read_text())
    assert policy_file_writable(str(f)) is True
    os.chmod(f, 0o444)
    try:
        if os.geteuid() == 0:
            pytest.skip("root ignores file modes")
        assert policy_file_writable(str(f)) is False
    finally:
        os.chmod(f, stat.S_IRUSR | stat.S_IWUSR)


def test_policy_defaults() -> None:
    p, h = load_policy(str(PAPER_POLICY))
    assert p.mode == "PAPER"
    # R4 values, written out here (not read from the dataclass defaults)
    assert p.capital_cap_usd == 4.0
    assert p.cash_check_every_s == 600.0  # R131
    assert p.unit_usd == 1.0
    assert p.max_inventory_usd_per_market == 1.0
    assert p.session_loss_stop_usd == 2.0
    assert p.daily_loss_stop_usd == 3.0
    assert p.reducing_at_session_loss_frac == 0.5
    assert p.delta_min == 0.02
    assert p.tick_s == 10.0
    assert p.stale_reference_s == 120.0
    assert p.stale_resume_ticks == 3
    assert p.stale_pulls_per_hour_trip == 3
    assert p.breaker_trips_to_halt == 3
    assert p.gone_after_missed_reads == 2
    assert p.pending_lookup_after_s == 5.0
    assert p.reprice_min_ticks == 1
    assert p.reprice_toward_min == 0.01
    assert p.cancel_resend_after_s == 60.0
    assert p.cancel_resend_max == 3
    assert p.take_edge_minus_u == 0.20
    assert p.take_min_order_age == timedelta(minutes=10)
    assert p.take_per_market_every == timedelta(hours=1)
    assert p.take_live is False
    assert p.hold_log_every == timedelta(minutes=15)
    assert p.balance_tolerance_usd == 0.05
    assert p.hbar_fee_budget == 5.0
    assert p.net_timeout_s == 8.0
    assert p.metadata_refresh == timedelta(minutes=30)
    assert p.max_gap_h == 72.0
    assert p.max_ref_spread == 0.10
    assert p.llm_cap_agent_usd == 4.0
    assert p.llm_cap_try_usd == 1.0
    assert p.veto_timeout_s == 20.0
    assert p.review_cooldown == timedelta(minutes=10)
    assert p.seed_accounts == ("0.0.10942344",)
    assert p.prism_contract_id == "0.0.10942279"
    assert p.usdc_token_id == "0.0.456858"
    assert p.hedge_min_usd == 2.0
    assert p.cancel_all_timeout_s == 60.0
    # R126 per-venue stale windows; R54 EWMA parameters
    assert p.stale_deribit_s == 120.0
    assert p.stale_polymarket_s == 120.0
    assert p.stale_saucerswap_s == 360.0
    assert p.stale_chainlink_s == 1200.0
    assert p.ewma_sigma0 == 0.7
    assert p.ewma_half_life_s == 3600.0
    # R133 pricer fields [I: uncalibrated, today's values]
    assert p.sigma_f_floor == 0.02
    assert p.u_age_rate_min == 0.02
    assert p.sigma_f_half_life_s == 3600.0
    assert p.adjustable_basis_u == 0.01
    assert p.one_source_u == 0.02
    assert p.u_weight_floor == 0.005
    assert p.ewma_floor == 0.05
    # the file sets every field (no silent dataclass default), and each is inside the hash
    assert {k for _, k, _ in _every_value_line(PAPER_POLICY.read_text())} == set(Policy.__dataclass_fields__)
    assert p == Policy(**p.__dict__)
    live, live_h = load_policy(str(LIVE_POLICY))
    assert live.mode == "LIVE"
    # the two files differ in mode and in the scheduled events (ticket 20: the PAPER test event is not LIVE)
    assert live == Policy(**{**p.__dict__, "mode": "LIVE", "scheduled_events": live.scheduled_events})
    assert live.scheduled_events != p.scheduled_events
    assert live_h != h


def test_policy_rejects_unknown_and_missing_fields(tmp_path: Path) -> None:
    text = PAPER_POLICY.read_text()
    extra = tmp_path / "extra.toml"
    extra.write_text(text + "\nsurprise = 1\n")
    with pytest.raises(ValueError, match="surprise"):
        load_policy(str(extra))
    missing = tmp_path / "missing.toml"
    missing.write_text("\n".join(ln for ln in text.splitlines() if not ln.startswith("delta_min")))
    with pytest.raises(ValueError, match="delta_min"):
        load_policy(str(missing))


def test_policy_is_frozen() -> None:
    p, _ = load_policy(str(PAPER_POLICY))
    with pytest.raises(AttributeError):
        p.capital_cap_usd = 100.0  # type: ignore[misc]


@pytest.mark.parametrize(
    ("line_start", "bad"),
    [
        ("take_live", 'take_live = "false"'),
        ("capital_cap_usd", 'capital_cap_usd = "4"'),
        ("capital_cap_usd", "capital_cap_usd = -400.0"),
        ("session_loss_stop_usd", "session_loss_stop_usd = true"),
        ("stale_resume_ticks", "stale_resume_ticks = 3.5"),
        ("breaker_trips_to_halt", "breaker_trips_to_halt = true"),
        ("tick_s", "tick_s = -10.0"),
        ("review_cooldown", "review_cooldown = -600"),
        ("prism_contract_id", "prism_contract_id = 10942279"),
        ("seed_accounts", "seed_accounts = [1]"),
        ("delta_min", 'delta_min = "0.02"'),
        ("stale_chainlink_s", "stale_chainlink_s = -1200.0"),
        ("stale_deribit_s", "stale_deribit_s = true"),
        ("ewma_sigma0", 'ewma_sigma0 = "0.7"'),
        ("ewma_half_life_s", "ewma_half_life_s = -3600.0"),
        ("ewma_floor", "ewma_floor = nan"),
    ],
)
def test_policy_rejects_wrong_types(tmp_path: Path, line_start: str, bad: str) -> None:
    lines = [bad if ln.startswith(line_start + " ") else ln for ln in PAPER_POLICY.read_text().splitlines()]
    f = tmp_path / "bad.toml"
    f.write_text("\n".join(lines) + "\n")
    with pytest.raises(ValueError, match=line_start):
        load_policy(str(f))


def test_policy_float_field_accepts_int(tmp_path: Path) -> None:
    lines = ["capital_cap_usd = 4" if ln.startswith("capital_cap_usd ") else ln
             for ln in PAPER_POLICY.read_text().splitlines()]
    f = tmp_path / "int.toml"
    f.write_text("\n".join(lines) + "\n")
    p, _ = load_policy(str(f))
    assert p.capital_cap_usd == 4.0 and isinstance(p.capital_cap_usd, float)


# --- R127: one written rule per numeric Policy field (spec 7.10) -----------------------------------------

NUMERIC = sorted(numeric_policy_fields())


def _with(tmp_path: Path, changes: dict[str, str]) -> Path:
    lines = []
    for ln in PAPER_POLICY.read_text().splitlines():
        key = ln.split("=", 1)[0].strip()
        lines.append(f"{key} = {changes[key]}" if "=" in ln and key in changes else ln)
    f = tmp_path / "p.toml"
    f.write_text("\n".join(lines) + "\n")
    return f


def test_every_numeric_field_has_a_rule() -> None:
    assert set(POLICY_RULES) == set(NUMERIC)


# 0 is valid for these (spec 7.10): psi (no skew); R133 adjustable_basis_u, one_source_u, u_age_rate_min (no term)
ZERO_OK = {"psi", "adjustable_basis_u", "one_source_u", "u_age_rate_min"}


@pytest.mark.parametrize("name", NUMERIC)
@pytest.mark.parametrize("bad", ["0", "-1", "inf", "nan"])
def test_policy_rejects_bad_numbers(tmp_path: Path, name: str, bad: str) -> None:
    assert name in POLICY_RULES, f"numeric Policy field {name} has no rule in POLICY_RULES"
    f = _with(tmp_path, {name: bad})
    if bad == "0" and name in ZERO_OK:
        assert getattr(load_policy(str(f))[0], name) == 0.0  # 0 is a written valid choice (spec 7.10)
        return
    with pytest.raises(ValueError, match=name):
        load_policy(str(f))


@pytest.mark.parametrize(
    ("changes", "ok"),
    [
        ({"ewma_floor": "0.8"}, False),  # above sigma0 0.7
        # R133 pricer fields (spec 7.10, gate-09 M3)
        ({"sigma_f_floor": "0.000001"}, True),
        ({"sigma_f_floor": "0.0000009"}, False),
        ({"sigma_f_floor": "1.0"}, False),
        ({"sigma_f_half_life_s": "1.0"}, True),
        ({"sigma_f_half_life_s": "0.9"}, False),
        ({"sigma_f_half_life_s": "86400.0"}, True),
        ({"sigma_f_half_life_s": "86401.0"}, False),
        ({"adjustable_basis_u": "0.4999"}, True),
        ({"adjustable_basis_u": "0.5"}, False),
        ({"one_source_u": "0.5"}, False),
        ({"u_age_rate_min": "0.9999"}, True),
        ({"u_age_rate_min": "1.0"}, False),
        ({"u_weight_floor": "0.000001"}, True),
        ({"u_weight_floor": "1e-160"}, False),
        ({"u_weight_floor": "0.5"}, True),
        ({"u_weight_floor": "0.51"}, False),
        ({"ewma_floor": "0.7"}, True),  # equal is allowed
        ({"ewma_sigma0": "10.0"}, True),  # 0 < ewma_sigma0 <= 10 [I] (controller, spec 7.10)
        ({"ewma_sigma0": "10.0001"}, False),
        ({"ewma_sigma0": "1e300"}, False),
        ({"stale_chainlink_s": "1201.0"}, False),
        ({"stale_chainlink_s": "1200.0"}, True),
        ({"stale_deribit_s": "3601.0"}, False),
        ({"stale_polymarket_s": "3601.0"}, False),
        ({"stale_saucerswap_s": "3601.0"}, False),
        ({"stale_saucerswap_s": "3600.0"}, True),
        ({"delta_min": "0.5"}, False),
        ({"take_edge_minus_u": "1.0"}, False),
        ({"reprice_toward_min": "1.0"}, False),
        ({"reducing_at_session_loss_frac": "1.0"}, True),
        ({"reducing_at_session_loss_frac": "1.01"}, False),
        ({"psi": "0.3"}, True),
    ],
)
def test_policy_bounds(tmp_path: Path, changes: dict[str, str], ok: bool) -> None:
    f = _with(tmp_path, changes)
    if ok:
        load_policy(str(f))
    else:
        with pytest.raises(ValueError, match=next(iter(changes))):
            load_policy(str(f))


def test_bad_policy_preflight_fails_closed(tmp_path: Path) -> None:
    """A bad Policy value: load_policy raises, and the agent start exits non-zero before it builds or
    writes anything (no Store, no record log)."""
    bad = _with(tmp_path, {"ewma_sigma0": "nan"})
    with pytest.raises(ValueError, match="ewma_sigma0"):
        load_policy(str(bad))
    env = {
        "PYTHONPATH": str(REPO_ROOT / "src"), "POLICY_PATH": str(bad), "STORE_PATH": str(tmp_path / "s.db"),
        "JSONL_PATH": str(tmp_path / "r.jsonl"), "HEDERA_NETWORK": "testnet", "HEDERA_ACCOUNT_ID": "0.0.1",
        "EVM_ADDRESS": "0x" + "0" * 40, "MIRROR_BASE_URL": "https://mirror.invalid",
    }
    out = subprocess.run([sys.executable, "-m", "mercatrix.agent"], env=env, capture_output=True, text=True,
                         timeout=60, check=False)
    assert out.returncode == 2, out.stderr
    assert "ewma_sigma0" in out.stderr
    assert "Traceback" not in out.stderr
    assert not (tmp_path / "s.db").exists() and not (tmp_path / "r.jsonl").exists()


PRICER_FIELDS = {"sigma_f_floor": "0.03", "u_age_rate_min": "0.04", "sigma_f_half_life_s": "1800.0",
                 "adjustable_basis_u": "0.015", "one_source_u": "0.025", "u_weight_floor": "0.006"}


def test_policy_hash_covers_pricer_fields() -> None:
    """R133: every pricer constant is a hashed Policy field in both shipped files, with a written rule (R127) and
    a place in the `config` record summary; changing one changes the hash."""
    from mercatrix.records import config_summary

    for path in (PAPER_POLICY, LIVE_POLICY):
        text = path.read_text()
        base = policy_hash(text)
        for name, new in PRICER_FIELDS.items():
            line = re.search(rf"^{name} = .*$", text, re.MULTILINE)
            assert line is not None, (path.name, name)
            changed = text.replace(line.group(0), f"{name} = {new}")
            assert policy_hash(changed) != base, name
            assert name in POLICY_RULES, name
    summary = config_summary(load_policy(str(PAPER_POLICY))[0])
    assert summary["pr"] == {"sf": 0.02, "ar": 0.02, "hl": 3600.0, "ab": 0.01, "s1": 0.02, "wf": 0.005}


def test_cash_check_every_s_default() -> None:
    """R4, R131 (gate 04b F7): the periodic cash check runs every 600 s."""
    assert load_policy(str(PAPER_POLICY))[0].cash_check_every_s == 600.0
    assert load_policy(str(LIVE_POLICY))[0].cash_check_every_s == 600.0
