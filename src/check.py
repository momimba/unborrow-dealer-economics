"""Reconcile saved CSVs to raw UI observations, public path responses and independent book arithmetic."""

from __future__ import annotations

import csv
import json
import re
from collections import Counter
from datetime import datetime
from decimal import Decimal as D
from fractions import Fraction
from math import ceil
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory

from build import build, csv_write
from check_benchmark import check_axis, original_files, verify_curve
from market import ROOT, A, V, read

U = 10**7
OUT = ROOT / "data"


def table(name):
    with (OUT / (name + ".csv")).open(encoding="utf8") as f:
        rows = list(csv.DictReader(f))
    assert rows and all(
        all(
            v is not None and not re.fullmatch(r"(?i)inf|nan|-inf|#ref!|#value!|#div/0!", v)
            for v in x.values()
        )
        for x in rows
    )
    return rows


def atoms(z):
    p = D(z.replace(",", "")) * U
    assert p == int(p)
    return int(p)


def check_quantity(cols, table_rows):
    counts = Counter(tuple(r[k] for k in cols) for r in table_rows)
    assert all(n == 1 for n in counts.values()), (cols, counts.most_common(1))


def independent_take(bids, start, end):
    """Intersect the payoff interval with each bid band, using exact rational prices."""
    limit = 0
    used = 0
    total = 0
    for level in bids:
        prior = limit
        limit += atoms(level["amount"])
        y = max(0, min(limit, end) - max(start, prior))
        if y:
            used += y
            total += ceil(y / Fraction(level["price_r"]["n"], level["price_r"]["d"]))
        if limit >= end:
            break
    assert used == end - start
    return total


def pool_at(a):
    if not a["pool_evidence"]:
        assert a["pool_state_known"] == "0"
        return None
    name, _, key = a["pool_evidence"].partition("#")
    obj = read(ROOT / name)
    if key:
        for field in key.split("."):
            obj = obj[field]
    (record,) = obj["data"]["_embedded"]["records"]
    assert record["last_modified_ledger"] <= int(a["book_ledger"]) <= obj["ledger"]
    assert record["fee_bp"] == 30
    reserves = tuple(atoms(r["amount"]) for r in record["reserves"])
    assert reserves == (atoms(a["pool_reserve_xlm"]), atoms(a["pool_reserve_usdc"]))
    return reserves


def independent_path(bids, pool, *amounts):
    # Exact rational AMM math independent of the model's integer implementation.
    output = []
    taken = 0
    for y in amounts:
        x = independent_take(bids, taken, taken + y)
        if pool and pool[1] > y:
            dx = ceil((Fraction(pool[0] * pool[1], pool[1] - y) - pool[0]) / Fraction(997, 1000))
            if dx < x:
                pool = (pool[0] + dx, pool[1] - y)
                output.append(("Pool", dx))
                continue
        taken += y
        output.append(("Bids", x))
    return output


def independent_inventory(r, source, audit):
    a = audit[r["raw_file"]]
    book = read(ROOT / r["raw_file"])[a["chosen_book"]]["book"]["data"]
    bids = book["bids"]

    def price(entry):
        return Fraction(entry["price_r"]["n"], entry["price_r"]["d"])

    mid = (price(bids[0]) + price(book["asks"][0])) / 2
    target = atoms(r["target_usdc"])
    cap = atoms(r["parity_payout_xlm"])
    sale = atoms(r["sale_net_of_network_xlm"])
    proceeds = atoms(r["classic_sale_at_cap_usdc"])
    assert cap == sale + atoms(source[r["raw_file"], V[0]]["hedge_fee_xlm"])
    pool = pool_at(a)

    def buy(y):
        return independent_path(bids, pool, y)[0][1]

    assert buy(proceeds) <= sale < buy(proceeds + 1)
    assert D(r["net_at_cap_usdc"]) * U == proceeds - target
    assert D(r["net_at_cap_if_all_at_mid_usdc"]) * U == int(sale * mid) - target
    assert atoms(r["full_mid_input_xlm"]) == ceil(target / mid)
    assert abs(
        D(r["total_swap_shortfall_at_mid_usdc"])
        + D(r["classic_pool_saving_usdc"])
        - D(r["spread_cost_at_target_usdc"])
        - D(r["depth_cost_at_target_usdc"])
    ) <= D("2e-9")
    assert abs((D(target) / proceeds - 1) * 10000 - D(r["required_price_improvement_bp"])) <= D("5e-7")

    def mixed_cost(k):
        matched = ceil(Fraction(k * target, 1000))
        return ceil(matched / mid) + buy(target - matched)

    if r["first_mid_share_to_cover_pct"]:
        n = int(D(r["first_mid_share_to_cover_pct"]) * 10)
        assert 0 <= n <= 1000 and mixed_cost(n) <= sale
        assert n == 0 or mixed_cost(n - 1) > sale
        assert atoms(r["matched_flow_usdc"]) == ceil(Fraction(n * target, 1000))
        assert atoms(r["cost_with_matched_flow_xlm"]) == mixed_cost(n) + cap - sale
    else:
        assert mixed_cost(1000) > sale


def independent_delays(rows, costs):
    check_quantity(["window", "debt_usdc", "delay_target_sec"], rows)
    sample_keys = set()
    for r in rows:
        b0 = read(ROOT / r["first_raw"])[r["first_sample"]]["book"]
        b1 = read(ROOT / r["later_raw"])[r["later_sample"]]["book"]
        start = datetime.fromisoformat(b0["ended"].replace("Z", "+00:00"))
        end = datetime.fromisoformat(b1["ended"].replace("Z", "+00:00"))
        gap = D(str((end - start).total_seconds()))
        assert gap == D(r["delay_observed_sec"]) and gap >= D(r["delay_target_sec"])
        assert (gap - D(r["delay_target_sec"]) <= 15) == (r["within_15s_of_target"] == "1")
        assert b0["ledger"] == int(r["first_book_ledger"]) and b1["ledger"] == int(
            r["later_book_ledger"]
        )
        sample_keys.add((r["window"], r["delay_target_sec"], start, end))
        debt = int(r["debt_usdc"]) * U
        bids = b1["data"]["bids"]
        assert independent_take(b0["data"]["bids"], 0, debt // 2) == atoms(r["first_sale_xlm"])
        assert independent_take(bids, debt // 2, debt) == atoms(r["second_sale_conservative_xlm"])
        need, gas = costs[r["window"], r["debt_usdc"]]
        for policy in ("be", "plus5"):
            total = need + atoms(r["net_at_initial_" + policy + "_usdc"])
            x = atoms(r["payout_at_initial_" + policy + "_xlm"]) - gas
            assert independent_take(bids, 0, total) <= x < independent_take(bids, 0, total + 1)
        if r["delay_target_sec"] == "0":
            assert r["staged_later_xlm"] == r["staged_start_xlm"]
            assert D(r["net_at_initial_be_usdc"]) >= 0
    assert 6 * len(sample_keys) == len(rows)


def check_routes(audit, source, book_index):
    rows = table("classic_routes")
    assert len(rows) == len(audit)
    check_quantity(["window", "debt_usdc", "test"], rows)
    sales = {r["raw_file"]: r for r in table("exact_in") if r["venue"] == V[0]}
    gross = {r["raw_file"]: r for r in table("dealer") if r["venue"] == V[0]}
    missing, unexplained, multi = [], [], []
    gap = []
    for r in rows:
        name = r["raw_file"]
        log = audit[name]
        q = source[name, V[0]]
        assert r["best_input_xlm"] == q["input_xlm"] and r["best_output_usdc"] == q["output_usdc"]
        assert r["best_path"] == q["route"]
        if r["best_is_multihop"] == "1":
            assert log["reproduced_by"] == "Multi-hop"
            multi.append(name)
        raw = read(ROOT / name)
        paths = raw[log["chosen_path"]]["path"]["data"]["_embedded"]["records"]
        direct = [z for z in paths if not z["path"]]
        if not direct:
            missing.append(name)
            assert not r["direct_input_xlm"] and not r["direct_output_usdc"]
            continue
        (one,) = direct
        assert (
            r["direct_input_xlm"] == one["source_amount"]
            and r["direct_output_usdc"] == one["destination_amount"]
        )
        if r["test"] in ("PLUS5", "FIXED"):
            assert r["best_net_sale_usdc"] == sales[name]["net_profit_usdc"]
            diff = atoms(q["output_usdc"]) - atoms(one["destination_amount"])
            assert diff == atoms(r["output_gained_usdc"])
            assert D(r["best_net_sale_usdc"]) - D(r["direct_net_sale_usdc"]) == D(diff) / U
            residual = int(log["classic_minus_horizon_atoms"]) + diff
        else:
            diff = atoms(one["source_amount"]) - atoms(q["input_xlm"])
            assert diff == atoms(r["input_saved_xlm"])
            residual = int(log["classic_minus_horizon_atoms"]) - diff
        assert diff >= 0 and residual == int(r["direct_minus_quote_atoms"])
        gap.append(abs(residual))
        if abs(residual) > 10 or log["aligned_ledger"] != "1":
            unexplained.append(name)
        if r["test"] == "GROSS":
            assert r["best_min_payout_xlm"] == book_index[name]["quoted_min_xlm"]
            assert r["direct_min_payout_xlm"] == gross[name]["min_payout_xlm"]
            assert atoms(r["direct_min_payout_xlm"]) - atoms(r["best_min_payout_xlm"]) == diff
            assert (D(r["best_min_payout_xlm"]) <= D(r["direct_stage_cap_xlm"])) == (
                r["conditional_best_fits_direct_cap"] == "1"
            )
            if r["best_is_multihop"] == "1":
                assert atoms(r["conditional_matched_half_xlm"]) == ceil(
                    Fraction(atoms(q["input_xlm"]) * atoms(r["debt_usdc"]), 2 * atoms(q["output_usdc"]))
                )
    # Check the two w08 pool alternatives against the actual routed quote.
    case = "raw/w08/50-GROSS.json.gz"
    xrp = "XRP:GBXRPL45NPHCVMFFAYZVUVFFVKSIZ362ZXFP7I2ETNQ3QKZMFLPRDTD5"
    from market import ISSUER

    expected = [(xrp, "USDC:" + ISSUER), ("native", xrp)]
    best = source[case, V[0]]
    target = atoms(best["output_usdc"])
    pools = read(ROOT / "raw/w08_bridge_check.json")["pools"]
    for data, (pay, receive) in zip(pools[::-1], expected, strict=True):
        (record,) = data["data"]["_embedded"]["records"]
        assert (
            record["last_modified_ledger"] <= int(best["ledger"]) <= data["ledger"]
            and record["fee_bp"] == 30
        )
        balances = {z["asset"]: atoms(z["amount"]) for z in record["reserves"]}
        assert set(balances) == {pay, receive}
        target = ceil(Fraction(1000 * balances[pay] * target, 997 * (balances[receive] - target)))
    assert target == 5295237302 > atoms(best["input_xlm"])
    return dict(
        checked_direct=len(gap),
        max_direct_discrepancy_atoms=max(gap),
        missing_direct_records=missing,
        direct_outside_tolerance=unexplained,
        indirect_winners=multi,
        w08_both_legs_pools_only_xlm=str(D(target) / U),
        w08_best_xlm=best["input_xlm"],
    )


def verify_first_leg():
    rows = table("first_leg")
    check_quantity(["window", "debt_usdc"], rows)
    assert len(rows) == len({r["window"] for r in rows}) * 6
    stages = {r["raw_file"]: r for r in table("staging") if r["sample"] == "GROSS"}
    prices = {r["raw_file"]: r for r in table("classic_control")}
    checked = []
    for r in rows:
        frame = read(ROOT / r["raw_file"])
        s = stages[r["paired_raw_file"]]
        assert frame["plan"] == read(ROOT / r["paired_raw_file"])["plan"]
        assert atoms(r["first_target_usdc"]) * 2 == atoms(s["debt_usdc"])
        assert s["first_xlm"] == r["modeled_first_xlm"]
        assert (
            r["direct_stage_xlm"] == s["staged_total_xlm"] and r["direct_cap_xlm"] == s["parity_cap_xlm"]
        )
        assert prices[r["paired_raw_file"]]["best_one_or_two_min_xlm"] == r["direct_hedge_xlm"]
        if r["status"] != "matched":
            assert r["best_cap_xlm"] == ""
            continue
        h = frame[r["chosen_read"]]
        assert int(r["ledger"]) == int(r["half_ledger"]) == int(s["book_ledger"]) == h["ledger"]
        assert r["half_utc"] == h["ended"] and D(r["half_midpoint_gap_sec"]) <= 5
        records = h["data"]["_embedded"]["records"]
        assert all(atoms(x["destination_amount"]) == atoms(s["debt_usdc"]) // 2 for x in records)
        assert min(atoms(x["source_amount"]) for x in records) == atoms(r["best_half_xlm"])
        (direct,) = [x for x in records if not x["path"]]
        residual = atoms(s["first_xlm"]) - atoms(direct["source_amount"])
        assert abs(residual) <= 10 and residual == int(r["model_minus_quote_atoms"])
        assert D(r["best_stage_xlm"]) <= D(r["direct_stage_xlm"]) and D(r["best_hedge_xlm"]) <= D(
            r["direct_hedge_xlm"]
        )
        assert (D(r["best_hedge_xlm"]) <= D(r["best_cap_xlm"])) == (r["dealer_meets_cap"] == "1")
        if not r["indirect_option"]:
            assert (
                r["best_stage_xlm"] == r["direct_stage_xlm"] and r["best_cap_xlm"] == r["direct_cap_xlm"]
            )
            assert r["best_hedge_xlm"] == r["direct_hedge_xlm"]
        else:
            assert any(
                atoms(x["source_amount"]) == atoms(r["indirect_xlm"]) and x["path"] for x in records
            )
        checked.append(r)
    return dict(
        observed=len(rows),
        checked=len(checked),
        status_counts=Counter(r["status"] for r in rows),
        max_error_atoms=max((abs(int(r["model_minus_quote_atoms"])) for r in checked), default=None),
        indirect_alternatives=sum(bool(r["indirect_option"]) for r in checked),
        indirect_savings=sum(D(r["stage_saving_bp"]) > 0 for r in checked),
        meets_cap=sum(int(r["dealer_meets_cap"]) for r in checked),
    )


def main():
    if not __debug__:
        raise RuntimeError("Assertions must be enabled")
    t = build()
    with TemporaryDirectory() as folder:
        for name, rows in t.items():
            f = Path(folder) / (name + ".csv")
            csv_write(f, rows)
            assert f.read_bytes() == (OUT / f.name).read_bytes(), f.name + " is stale"
    assert set(f.stem for f in OUT.glob("*.csv")) == set(t)
    w = table("windows")
    n = len(w)
    assert all(
        a["end_utc"] < b["start_utc"] and int(a["last_horizon_ledger"]) < int(b["first_horizon_ledger"])
        for a, b in zip(w, w[1:])
    )
    for name, num in [
        ("summary", 6),
        ("exact_out", n * 6),
        ("exact_in", n * 36),
        ("dealer", n * 18),
        ("scenarios", n * 6 * len(A["cases"])),
        ("audit", n * 27),
        ("staging", n * 12),
        ("quotes", n * 81),
        ("inventory", n * 6),
        ("classic_control", n * 6),
        ("robustness", 6 if n < 3 else 12),
        ("split", n * 6),
    ]:
        assert len(t[name]) == num, name
    quotes = table("quotes")
    audit = {r["raw_file"]: r for r in table("audit")}
    check_quantity(["window", "debt_usdc", "test", "venue"], quotes)
    check_quantity(["window", "debt_usdc", "venue"], table("dealer"))
    check_quantity(["window", "debt_usdc", "case"], table("scenarios"))
    for r in quotes:
        f = read(ROOT / r["raw_file"])
        m = r["method"]
        fixed_in = m in ("strict-send", "EXACT_IN")
        assert fixed_in == (r["test"] in ("FIXED", "PLUS5"))
        assert r["direction"] == "XLM to USDC"
        assert (r["input_xlm"] if fixed_in else r["output_usdc"]) == f["plan"]["amount"]
        if r["venue"] == V[0]:
            h = f[audit[r["raw_file"]]["chosen_path"]]["path"]
            records = h["data"]["_embedded"]["records"]
            assert int(r["ledger"]) == h["ledger"]
            assert min(D(x["source_amount"]) for x in records) == D(r["input_xlm"])
            assert max(D(x["destination_amount"]) for x in records) == D(r["output_usdc"])
        else:
            (ui,) = [f[k] for k in ("first", "second") if f[k]["venue"] == r["venue"].lower()]
            assert atoms(ui["io"][0]) == atoms(r["input_xlm"]) and atoms(ui["io"][1]) == atoms(
                r["output_usdc"]
            )
            assert r["start_utc"] == ui["start"] and r["end_utc"] == ui["end"]
            assert ("SDEX" in ui["protocols"]) == (r["venue"] == V[2])
            assert all(p in ui["txt"] for p in r["route"].split(" | "))
    stage = table("staging")
    for s in stage:
        a = audit[s["raw_file"]]
        bids = read(ROOT / s["raw_file"])[a["chosen_book"]]["book"]["data"]["bids"]
        debt = int(s["debt_usdc"]) * U
        legs = independent_path(bids, pool_at(a), debt // 2, debt // 2)
        assert (s["first_source"], atoms(s["first_xlm"])) == legs[0]
        assert (s["second_source"], atoms(s["second_xlm"])) == legs[1]
        assert atoms(s["staged_total_xlm"]) == atoms(s["synthetic_initial_xlm"]) - atoms(
            s["left_in_pool_xlm"]
        ) + atoms(s["staged_wallet_fee_xlm"])
        assert (
            s["single_withdrawal_blocked"]
            == s["both_legs_pass"]
            == s["cash_and_utilization_pass"]
            == "1"
        )
        assert min(D(s["prepay_hf1"]), D(s["prepay_hf2"])) >= D("1.0000100")
    source = {(q["raw_file"], q["venue"]): q for q in quotes}
    for r in table("exact_out"):
        for v, k in zip(V, ("classic_xlm", "soroban_only_xlm", "all_routes_xlm")):
            assert r[k] == source[r["raw_file"], v]["input_xlm"]
        assert r["all_routes_family"] == source[r["raw_file"], V[2]]["family"]
        assert D(r["soroban_extra_vs_classic_bp"]) == (
            (D(r["soroban_only_xlm"]) / D(r["classic_xlm"]) - 1) * 10000
        ).quantize(D(".000001"))
    for r in table("dealer"):
        q = source[r["raw_file"], r["venue"]]
        assert D(r["gross_target_usdc"]) == D(r["debt_usdc"]) + D(r["funding_usdc"]) + D(
            r["rebalance_usdc"]
        ) + D(r["transfer_usdc"])
        assert r["gross_target_usdc"] == q["output_usdc"]
        if r["venue"] == V[0]:
            payload = read(ROOT / r["raw_file"])[audit[r["raw_file"]]["chosen_path"]]["path"]
            (one,) = [z for z in payload["data"]["_embedded"]["records"] if not z["path"]]
            assert r["input_for_target_xlm"] == one["source_amount"] and r["route"] == "XLM > USDC"
        else:
            assert r["input_for_target_xlm"] == q["input_xlm"]
        assert D(r["min_payout_xlm"]) == D(r["input_for_target_xlm"]) + D(r["hedge_fee_xlm"])
        assert (D(r["min_payout_xlm"]) <= D(r["parity_cap_xlm"])) == (r["parity_possible"] == "1")
        if r["venue"] == V[0]:
            bids = read(ROOT / r["raw_file"])[audit[r["raw_file"]]["chosen_book"]]["book"]["data"][
                "bids"
            ]
            target = atoms(r["gross_target_usdc"])
            gas = atoms(r["hedge_fee_xlm"])
            assert atoms(r["classic_book_min_xlm"]) == independent_take(bids, 0, target) + gas
            routed = independent_path(bids, pool_at(audit[r["raw_file"]]), target)[0][1]
            assert atoms(r["classic_routed_min_xlm"]) == routed + gas
            assert abs(atoms(r["input_for_target_xlm"]) - routed) <= 10
        else:
            assert (D(r["min_payout_xlm"]) <= D(r["min_bracket_cap_xlm"])) == (
                r["parity_on_all_3_books"] == "1"
            )
            assert (D(r["min_payout_xlm"]) <= D(r["max_bracket_cap_xlm"])) == (
                r["parity_on_any_book"] == "1"
            )
    scenarios = {r["raw_file"]: r for r in table("scenarios") if r["case"] == "base"}
    independent_delays(
        table("delay"),
        {
            (r["window"], r["debt_usdc"]): (atoms(r["gross_required_usdc"]), atoms(r["hedge_fee_xlm"]))
            for r in scenarios.values()
        },
    )
    for r in table("inventory"):
        independent_inventory(r, source, audit)
        assert r["net_at_cap_usdc"] == scenarios[r["raw_file"]]["parity_profit_usdc"]
    for r in table("classic_control"):
        a = audit[r["raw_file"]]
        c = scenarios[r["raw_file"]]
        bids = read(ROOT / r["raw_file"])[a["chosen_book"]]["book"]["data"]["bids"]
        half = int(r["debt_usdc"]) * U // 2
        seq = independent_path(bids, pool_at(a), half, atoms(c["gross_required_usdc"]) - half)
        assert atoms(r["two_operation_min_xlm"]) == sum(x for _, x in seq) + 2 * atoms(
            c["hedge_fee_xlm"]
        )
        assert r["routed_profit_at_cap_usdc"] == c["parity_profit_usdc"]
        assert r["routed_cap_xlm"] == c["max_payout_at_parity_xlm"]
        assert r["routed_min_xlm"] == c["min_payout_xlm"]
        if a["pool_state_known"] == "0":
            assert r["routed_min_xlm"] == r["bid_only_min_xlm"]
            assert r["routed_stage_xlm"] == r["bid_only_stage_xlm"]
    spaced = []
    for window in w[::-1]:
        stamp = datetime.fromisoformat(window["start_utc"].replace("Z", "+00:00"))
        if all((t - stamp).total_seconds() >= 5400 for _, t in spaced):
            spaced.append((window["window"], stamp))
    kept = [s for s, _ in reversed(spaced)]
    for r in table("robustness"):
        observations = [
            x
            for x in table("exact_out")
            if x["debt_usdc"] == r["debt_usdc"] and (r["sample"] == "all" or x["window"] in kept)
        ]
        assert len(observations) == int(r["n"])
        assert sum(
            int(r[k])
            for k in ("classic_cheaper_all_3_n", "soroban_cheaper_all_3_n", "sign_ambiguous_or_tied_n")
        ) == len(observations)
        assert int(r["stable_n"]) == sum(x["stable_horizon"] == "1" for x in observations)
        assert int(r["stable_sdex_via_soroswap_n"]) == sum(
            x["stable_horizon"] == "1" and x["all_routes_family"] == V[0] for x in observations
        )
        assert int(r["soroban_covers_all_3_caps_n"]) <= int(r["soroban_covers_staged_cap_n"])
    for r in table("exact_in"):
        q = source[r["raw_file"], r["venue"]]
        a = audit[r["raw_file"]]
        assert r["all_routes_overlap"] == a["route_overlap"]
        common = set(source[r["raw_file"], V[1]]["platform"].split("+")) & set(
            source[r["raw_file"], V[2]]["platform"].split("+")
        )
        assert r["shared_soroban_platforms"] == "+".join(sorted(common))
        if r["test"] == "FIXED":
            assert r["initial_staged_cap_xlm"] == r["premium_at_lock_vs_stage_bp"] == ""
        elif r["premium_at_lock_vs_stage_bp"]:
            (z,) = [
                s
                for s in stage
                if s["window"] == r["window"]
                and s["debt_usdc"] == r["debt_usdc"]
                and s["sample"] == "OUT"
            ]
            assert r["initial_staged_cap_xlm"] == z["parity_cap_xlm"]
        assert q["input_xlm"] == r["fixed_payout_xlm"] and q["output_usdc"] == r["quoted_usdc"]
        est = (
            D(q["output_usdc"])
            - D(r["debt_usdc"])
            - D(r["funding_usdc"])
            - D(r["rebalance_usdc"])
            - D(r["hedge_fee_mark_usdc"])
        )
        assert abs(D(r["net_profit_usdc"]) - est) <= D("0.000000006")
    for s in table("summary"):
        subset = [r for r in table("exact_out") if r["debt_usdc"] == s["debt_usdc"]]
        assert len(subset) == n
        for k in ("classic_xlm", "soroban_only_xlm", "all_routes_xlm"):
            assert abs(D(s[k]) - median(D(x[k]) for x in subset)) <= D("0.00000005")
        fixed = [
            r["fixed_payout_xlm"]
            for r in table("exact_in")
            if r["debt_usdc"] == s["debt_usdc"] and r["test"] == "FIXED"
        ]
        assert len(fixed) == 3 * n and len(set(fixed)) == 1
    out_audit = [r for r in audit.values() if r["test"] == "OUT"]
    no_match = [r["raw_file"] for r in audit.values() if r["aligned_ledger"] != "1"]
    drift = [r["raw_file"] for r in audit.values() if r["replicated_10_atoms"] != "1"]
    stats = {
        "replay": "byte-identical CSVs",
        "windows": n,
        "spaced_windows": kept,
        "original_collection": original_files(),
        "curve": verify_curve(quotes),
        "axis": check_axis(table, check_quantity) if "axis_quotes" in t else {},
        "first_leg": verify_first_leg() if "first_leg" in t else {},
        "classic_route_check": check_routes(
            audit, source, {r["raw_file"]: r for r in table("classic_control")}
        ),
        "utc_start": w[0]["start_utc"],
        "utc_end": w[-1]["end_utc"],
        "counts": {k: len(rows) for k, rows in sorted(t.items())},
        "nominal_comparisons": len(out_audit),
        "stable_nominal_brackets": sum(int(x["stable_horizon"]) for x in out_audit),
        "late_or_missing_delayed_cases": n * 24
        - sum(int(r["within_15s_of_target"]) for r in t["delay"]),
        "max_nominal_venue_midpoint_gap_seconds": max(
            float(x["max_classic_to_ui_midpoint_sec"]) for x in out_audit
        ),
        "classic_pool_covered_triplets": sum(int(x["pool_state_known"]) for x in audit.values()),
        "classic_pool_best_triplets": sum(x["reproduced_by"] == "Pool" for x in audit.values()),
        "max_best_path_vs_direct_market_delta_atoms": {
            k: max(abs(int(x["classic_minus_horizon_atoms"])) for x in audit.values() if x["test"] == k)
            for k in ("OUT", "GROSS", "HALF", "FIXED", "PLUS5")
        },
        "unaligned_book_and_path": no_match,
        "not_replayed_within_10_atoms": [k for k in drift if audit[k]["reproduced_by"] != "Multi-hop"],
        "cross_checks": [
            "Checked bid intervals, reserve coverage and Classic pool math for successive withdrawals.",
            "Checked UI strings, scope, gross targets, direction, fees, margins, fixed inputs and medians.",
            "Verified inventory cost components, marginal prices, netting steps and bracket sensitivity.",
            "Replayed delayed dealer proceeds and the remaining second-sale volume against later bids.",
            "Tested one atom below each Classic minimum, target margin and above each parity cap.",
            "Rebuilt the five-window collection against its original file hashes.",
            "Verified AXIS assets, strict amounts, fees, time gaps, unavailable routes and backed depth.",
            "Compared Curve inclusion in each venue selection with the routes actually displayed.",
            "Checked indirect path winners separately against the direct alternative in the same response.",
        ],
        "caveat": "These checks verify arithmetic and saved quotes only. Trade execution, demand and actual dealer costs are unknown.",
    }
    print(json.dumps(stats, indent=2))


if __name__ == "__main__":
    main()
