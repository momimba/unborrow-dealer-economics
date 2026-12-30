"""Independent checks for the original collection, AXIS HTTP responses and public UI scopes."""

import hashlib
from collections import Counter
from datetime import datetime
from decimal import Decimal as D
from fractions import Fraction
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from urllib.parse import parse_qs, urlsplit

from build import build, csv_write
from market import ROOT, S, V, read


def original_files():
    origin = read(ROOT / "checks/original.json")
    assert origin["sha256"] == "fc04dc258ed36061db172deb5847f8eb66a937d677a89a1cd426da1ec94d4f86"

    def digest(p):
        return hashlib.sha256(p.read_bytes()).hexdigest()

    for f, h in origin["evidence_sha256"].items():
        assert digest(ROOT / f) == h, f
    with TemporaryDirectory() as folder:
        tables = build(origin["windows"])
        assert len(tables) == len(origin["table_sha256"])
        for name, rows in tables.items():
            f = Path(folder) / (name + ".csv")
            csv_write(f, rows)
            assert digest(f) == origin["table_sha256"]["data/" + f.name], f.name
    return dict(
        archive_sha256=origin["sha256"],
        original_files_preserved=len(origin["evidence_sha256"]),
        original_csvs_replayed_byte_for_byte=len(tables),
    )


def verify_curve(quotes):
    out = {}
    for v in V[1:]:
        eligible = [q for q in quotes if q["venue"] == v]
        nominal = [q for q in eligible if q["test"] == "OUT"]
        for q in eligible:
            b = read(ROOT / q["raw_file"])
            (ui,) = [b[k] for k in ("first", "second") if b[k]["venue"] == v.lower()]
            assert "Curve" in ui["protocols"]
            assert ("CURVE" in q["platform"].upper()) == ("CURVE" in q["route"].upper())
        out[v] = dict(
            enabled_n=len(eligible),
            selected_n=sum("CURVE" in q["platform"] for q in eligible),
            nominal_n=len(nominal),
            nominal_selected_n=sum("CURVE" in q["platform"] for q in nominal),
        )
    return out


def check_axis(table, check_quantity):
    quotes = table("axis_quotes")
    comp = table("axis_comparison")
    depth = table("axis_depth")
    levels = table("axis_levels") if (ROOT / "data/axis_levels.csv").exists() else []
    windows = {x["window"] for x in quotes}
    nw = len(windows)
    window_rows = table("axis_windows")
    assert {r["window"] for r in window_rows} == windows
    for r in window_rows:
        group = [x for x in comp if x["window"] == r["window"] and x["all_time_matched"] == "1"]
        assert len(group) == int(r["matched"])
        assert sum(x["same_ledger_as_horizon"] == "1" for x in group) == int(r["same_ledger_matched"])
        if group:
            assert abs(
                D(r["median_backed_bid_usdc"]) - median(D(t["backed_bid_usdc"]) for t in group)
            ) <= D("0.0000000005")
            assert max(D(x["backed_bid_usdc"]) for x in group) == D(r["high_backed_bid_usdc"])
    controls = table("axis_controls")
    assert len(controls) == nw * 2
    check_quantity(["window", "size_usdc"], controls)
    for size, scope in (("10.0000000", "control"), ("25.0000000", "routed")):
        prior = None
        for r in [x for x in controls if x["size_usdc"] == size]:
            axis = read(ROOT / r["raw_file"])["axis"][scope]
            routes = axis["data"].get("paths", [])
            ids = (
                sorted(routes[0]["path"][0]["orders"]) if routes and len(routes[0]["path"]) == 1 else []
            )
            if prior and ids:
                assert int(r["same_id_set"]) == int(prior == ids)
                assert sum(x in prior for x in ids) == int(r["ids_in_both_lists"])
            else:
                assert not r["same_id_set"] and not r["ids_in_both_lists"]
            prior = ids
    assert len(comp) == len(table("exact_out"))
    assert len(quotes) == 34 * nw and len(depth) == 6 * nw and len(table("axis_summary")) == 6
    check_quantity(["window", "debt_usdc", "test", "scope"], quotes)
    check_quantity(["window", "debt_usdc", "side", "level"], levels)
    check_quantity(["window", "debt_usdc"], depth)
    check_quantity(["window", "debt_usdc"], comp)
    refs = {(x["raw_file"], x["venue"]): x for x in table("quotes")}

    def mid(x, y):
        a, b = [datetime.fromisoformat(t.replace("Z", "+00:00")) for t in (x, y)]
        return a + (b - a) / 2

    def evidence(row, which):
        data = read(ROOT / row["raw_file"])
        b = read(ROOT / row["paired_raw_file"])
        assert data["plan"] == b["plan"]
        r = data["axis"][which]
        assert r["url"] == row["source"] and str(r["http"] or "") == row["http"]
        assert row["start_utc"] == r["started"] and row["end_utc"] == r["ended"]
        clock = mid(r["started"], r["ended"])
        errors = []
        for venue, key in zip(V, ("horizon", "soroban_only", "all_routes")):
            q = refs[row["paired_raw_file"], venue]
            gap = abs(clock - mid(q["start_utc"], q["end_utc"]))
            lag = D(str(gap.total_seconds()))
            errors.append(lag)
            assert lag == D(row[key + "_gap_sec"])
        assert D(row["max_gap_sec"]) == max(errors)
        ledger = r["data"].get("ledger") if r["http"] == 200 else None
        match = False
        if ledger:
            delta = ledger - int(row["horizon_ledger"])
            assert int(row["axis_ledger"]) == ledger and int(row["axis_minus_horizon_ledgers"]) == delta
            match = abs(delta) <= 2 and max(errors) <= 5
        assert match == (row["time_matched"] == "1")
        return b["plan"], r

    for row in quotes:
        control = row["test"] == "CONTROL"
        plan, r = evidence(row, "control" if control else row["scope"])
        side = plan["mode"] == "out"
        params = parse_qs(urlsplit(r["url"]).query)
        amount = D("10") if control else D(plan["amount"])
        assert params["amount"] == [str(int(amount * S))]
        assert params["direction"] == ["strict_receive" if side else "strict_send"]
        assert D(row["requested_usdc" if side else "requested_xlm"]) == amount
        assert row["trading_fee_bp"] == row["settlement_fee_bp"] == "0"
        if r["http"] == 200:
            assert r["data"]["status"] == row["status"]
            assert len(r["data"]["paths"]) == int(row["paths_returned"])
        else:
            assert row["status"] in ("network_error", "http_error")
        if row["status"] == "success":
            q = r["data"]["paths"][0]
            assert D(row["sold_xlm"]) * S == int(q["sold"])
            assert D(row["bought_usdc"]) * S == int(q["bought"])
            if row["axis_shortfall_vs_bid_bp"]:
                book = read(ROOT / row["raw_file"])["axis"]["depth"]["data"]
                assert book["ledger"] == int(row["axis_ledger"])
                rate = Fraction(int(q["bought"]), int(q["sold"]))
                bid = Fraction(book["bestBid"])
                assert abs(
                    10000 * (bid - rate) / bid - Fraction(row["axis_shortfall_vs_bid_bp"])
                ) <= Fraction(1, 2 * 10**6)
                if book["bestAsk"]:
                    midprice = (bid + Fraction(book["bestAsk"])) / 2
                    assert abs(
                        10000 * (midprice - rate) / midprice - Fraction(row["axis_shortfall_vs_mid_bp"])
                    ) <= Fraction(1, 2 * 10**6)
            if side:
                assert amount == D(row["bought_usdc"])
            else:
                assert amount == D(row["unused_xlm"]) + D(row["sold_xlm"])
            if row["test"] == "GROSS" and row["time_matched"] == "1":
                assert D(row["min_payout_at_1_order_fee_xlm"]) - D(row["sold_xlm"]) == D(".003")
                assert D(row["min_payout_at_8_order_fee_xlm"]) - D(row["sold_xlm"]) == D(".014")
        else:
            assert not any(
                row[k]
                for k in (
                    "sold_xlm",
                    "bought_usdc",
                    "price_usdc_per_xlm",
                    "min_payout_at_1_order_fee_xlm",
                    "min_payout_at_8_order_fee_xlm",
                    "net_at_1_order_fee_usdc",
                    "net_at_8_order_fee_usdc",
                    "selected_path",
                )
            )
    for row in depth:
        plan, r = evidence(row, "depth")
        data = r["data"]
        if row["status"] != "ok":
            assert not row["backed_bid_usdc"] and not row["spread_bp"]
            continue
        if data["bestBid"] and data["bestAsk"]:
            bid, ask = map(Fraction, (data["bestBid"], data["bestAsk"]))
            assert abs((ask - bid) * 20000 / (ask + bid) - Fraction(row["spread_bp"])) <= Fraction(
                1, 2 * 10**6
            )
        for side in ("bid", "ask"):
            part = [
                level
                for level in levels
                if level["raw_file"] == row["raw_file"] and level["side"] == side
            ]
            assert len(part) == len(data[side + "s"]) == int(row[side + "_levels"])
            x = y = 0
            for line, (p, q) in zip(part, data[side + "s"]):
                x += Fraction(q)
                y += Fraction(q) * Fraction(p)
                assert Fraction(line["cumulative_xlm"]) == x
                assert abs(Fraction(line["cumulative_usdc"]) - y) <= Fraction(1, 2 * 10**12)
            assert Fraction(row["backed_" + side + "_xlm"]) == x
            assert abs(Fraction(row["backed_" + side + "_usdc"]) - y) <= Fraction(1, 2 * 10**9)
    nominal = {(x["window"], x["debt_usdc"], x["scope"]): x for x in quotes if x["test"] == "OUT"}
    books = {(x["window"], x["debt_usdc"]): x for x in depth}
    for ref, row in zip(table("exact_out"), comp, strict=True):
        assert all(
            ref[k] == row[k]
            for k in (
                "window",
                "debt_usdc",
                "classic_xlm",
                "soroban_only_xlm",
                "all_routes_xlm",
                "ledger",
                "horizon_utc",
            )
        )
        if row["window"] not in windows:
            assert row["routed_status"] == row["direct_status"] == row["depth_status"] == "not_sampled"
            assert row["sampled"] == "0" and not row["axis_raw_file"]
            continue
        k = row["window"], row["debt_usdc"]
        b = books[k]
        assert row["backed_bid_usdc"] == b["backed_bid_usdc"] and row["axis_spread_bp"] == b["spread_bp"]
        for scope in ("routed", "direct"):
            x = nominal[(*k, scope)]
            assert row[scope + "_status"] == x["status"] and row[scope + "_xlm"] == x["sold_xlm"]
    pairs = [r for r in comp if r["sampled"] == "1"]
    assert len(pairs) == nw * 6
    assert all(r["window"] not in {"w01", "w02", "w03", "w04", "w05"} for r in pairs)
    for r in table("axis_summary"):
        sample = [x for x in pairs if x["debt_usdc"] == r["debt_usdc"]]
        assert len(sample) == int(r["sampled_n"]) == nw
        for sc in ("direct", "routed"):
            for name in ("success", "unfeasible", "rejected"):
                assert int(r[sc + "_" + name + "_n"]) == sum(x[sc + "_status"] == name for x in sample)
    gaps = [int(r["max_ledger_difference"]) for r in pairs if r["max_ledger_difference"]]
    return dict(
        windows=sorted(windows),
        nominal_pairs=len(pairs),
        matched=sum(x["all_time_matched"] == "1" for x in pairs),
        same_ledger=sum(x["same_ledger_as_horizon"] == "1" for x in pairs),
        max_gap_seconds=max(float(x["max_gap_sec"]) for x in pairs),
        max_ledger_gap=max(gaps, default=None),
        retries=sum(int(x["retried"]) for x in quotes + depth),
        book_responses=Counter(x["status"] for x in depth),
        status_by_request={
            k: Counter(x["status"] for x in quotes if x["test"] + "_" + x["scope"] == k)
            for k in sorted({x["test"] + "_" + x["scope"] for x in quotes})
        },
    )
