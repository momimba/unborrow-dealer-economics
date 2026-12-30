"""Independent AXIS benchmark. Join on the original plan, never on a rounded timestamp."""

from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal as D
from statistics import median
from urllib.parse import parse_qs, urlsplit

from market import (
    ASSETS,
    BPS,
    RAW,
    ROOT,
    SIZES,
    S,
    V,
    atom,
    dec,
    delta_bps,
    elapsed,
    fmt,
    read,
)

FEES = read(RAW / "axis_fees.json")
PAIR = "XLM/" + ASSETS["U"]
STEP = "0.00000001"
MAX_GAP_SEC = 5
MAX_GAP_LEDGERS = 2
TRADE_EXAMPLES = {
    1: D(FEES["network_examples_xlm"]["trade_1_order"]),
    8: D(FEES["network_examples_xlm"]["trade_8_orders"]),
}


def check_url(r, endpoint, expected):
    url = urlsplit(r["url"])
    assert url.scheme == "https" and url.netloc == "api.axis.markets"
    assert url.path == "/" + endpoint and not url.fragment
    assert parse_qs(url.query, keep_blank_values=True) == {k: [str(v)] for k, v in expected.items()}
    assert elapsed(r["started"], r["ended"]) >= 0
    if "prior" in r:
        prior = r["prior"]
        assert prior["url"] == r["url"] and elapsed(prior["ended"], r["started"]) >= 0
        assert prior["http"] in (None, 409) or prior["http"] >= 500


def timing(r, trio):
    lag = [
        abs(elapsed(r["started"], q["start_utc"]) + elapsed(r["ended"], q["end_utc"])) / 2 for q in trio
    ]
    ledger = r["data"].get("ledger") if r["http"] == 200 else None
    diff = ledger - trio[0]["ledger"] if ledger else None
    matched = diff is not None and abs(diff) <= MAX_GAP_LEDGERS and max(lag) <= MAX_GAP_SEC
    return dict(
        start_utc=r["started"],
        end_utc=r["ended"],
        axis_ledger=ledger or "",
        horizon_ledger=trio[0]["ledger"],
        axis_minus_horizon_ledgers=diff,
        horizon_gap_sec=dec(lag[0], 4),
        soroban_only_gap_sec=dec(lag[1], 4),
        all_routes_gap_sec=dec(lag[2], 4),
        max_gap_sec=dec(max(lag), 4),
        time_matched=int(matched),
        http=r["http"],
        retried=int("prior" in r),
        first_http=r.get("prior", r)["http"],
    )


def parse_quote(r, amount, receive, direct):
    direction = "strict_receive" if receive else "strict_send"
    params = dict(sellingAsset="XLM", buyingAsset=ASSETS["U"], direction=direction, amount=amount)
    if direct:
        params["direct"] = "true"
    check_url(r, "quote", params)
    b = r["data"]
    result = dict(
        direction=direction,
        requested_usdc=fmt(amount) if receive else "",
        requested_xlm="" if receive else fmt(amount),
        status="http_error" if r["http"] else "network_error",
        reason=b.get("error", ""),
        paths_returned="",
        sold_xlm="",
        bought_usdc="",
        unused_xlm="",
        price_usdc_per_xlm="",
        selected_path="",
        hops="",
        listed_orders_including_spares="",
        direct_worst_xlm_per_usdc="",
    )
    if r["http"] != 200:
        return result
    assert b["direction"] == direction and b["ledger"] > 0
    assert b["sellingAsset"] == ASSETS["X"] and b["buyingAsset"] == ASSETS["U"]
    status, paths = b["status"], b["paths"]
    assert status in ("success", "unfeasible", "rejected")
    assert (status == "success") == bool(paths) and len(paths) <= 10
    result.update(status=status, paths_returned=len(paths))
    if not paths:
        return result
    for route in paths:
        hops = route["path"]
        sold, bought = int(route["sold"]), int(route["bought"])
        assert sold > 0 and bought > 0 and (bought == amount if receive else sold <= amount)
        assert 1 <= len(hops) <= (1 if direct else 3)
        assert hops[0]["selling"] == ASSETS["X"] and hops[-1]["buying"] == ASSETS["U"]
        assert all(x["buying"] == y["selling"] for x, y in zip(hops, hops[1:]))
        assert all(h["orders"] and int(h["worstPrice"]) > 0 for h in hops)
        assert sum(len(h["orders"]) for h in hops) <= 19
    # AXIS lists best first. Direct paths can occur in either request.
    best = paths[0]
    sold, bought, hops = int(best["sold"]), int(best["bought"]), best["path"]
    if receive:
        assert sold == min(int(v["sold"]) for v in paths)
    else:
        assert bought == max(int(v["bought"]) for v in paths)
    result.update(
        sold_xlm=fmt(sold),
        bought_usdc=fmt(bought),
        unused_xlm="" if receive else fmt(amount - sold),
        price_usdc_per_xlm=dec(D(bought) / sold, 11),
        selected_path=" > ".join(["XLM"] + [h["buying"] for h in hops[:-1]] + ["USDC"]),
        hops=len(hops),
        listed_orders_including_spares=sum(len(h["orders"]) for h in hops),
        direct_worst_xlm_per_usdc=dec(D(hops[0]["worstPrice"]) / 10**18, 18) if len(hops) == 1 else "",
    )
    return result


def quote_row(name, r, trio, base, plan, file, depth=None):
    control = name == "control"
    test = "CONTROL" if control else plan["kind"]
    q = parse_quote(
        r, 10 * S if control else atom(plan["amount"]), plan["mode"] == "out", name != "routed"
    )
    t = timing(r, trio)
    row = dict(
        window=plan["window"],
        debt_usdc="" if control else plan["d"],
        test=test,
        scope="direct" if control else name,
        **q,
        **t,
        trading_fee_bp=FEES["trading_fee_bp"],
        settlement_fee_bp=FEES["settlement_commission_bp"],
        fee_example_1_order_xlm=FEES["network_examples_xlm"]["trade_1_order"],
        fee_example_8_orders_xlm=FEES["network_examples_xlm"]["trade_8_orders"],
        min_payout_at_1_order_fee_xlm="",
        min_payout_at_8_order_fee_xlm="",
        staged_cap_xlm="",
        net_at_1_order_fee_usdc="",
        net_at_8_order_fee_usdc="",
        extra_vs_classic_exact_out_bp="",
        output_vs_classic_exact_in_bp="",
        axis_shortfall_vs_bid_bp="",
        axis_shortfall_vs_mid_bp="",
        source=r["url"],
        raw_file=file,
        paired_raw_file=trio[0]["raw_file"],
    )
    if q["status"] == "success" and depth and depth["http"] == 200:
        b = depth["data"]
        if b["ledger"] == t["axis_ledger"] and b["bestBid"]:
            bid = D(b["bestBid"])
            rate = D(q["bought_usdc"]) / D(q["sold_xlm"])
            row["axis_shortfall_vs_bid_bp"] = dec(-delta_bps(rate, bid))
            if b["bestAsk"]:
                row["axis_shortfall_vs_mid_bp"] = dec(-delta_bps(rate, (bid + D(b["bestAsk"])) / 2))
    # Keep unsuccessful, unmatched and small health checks out of the dealer economics.
    if q["status"] != "success" or control or not t["time_matched"]:
        return row
    if q["requested_usdc"]:
        row["extra_vs_classic_exact_out_bp"] = dec(delta_bps(q["sold_xlm"], trio[0]["input_xlm"]))
    else:
        row["output_vs_classic_exact_in_bp"] = dec(delta_bps(q["bought_usdc"], trio[0]["output_usdc"]))
    if test == "GROSS":
        assert q["requested_usdc"] == base["gross_target_usdc"]
        row["staged_cap_xlm"] = base["parity_cap_xlm"]
        for n, fee in TRADE_EXAMPLES.items():
            row[f"min_payout_at_{n}_order_fee_xlm"] = dec(D(q["sold_xlm"]) + fee, 7)
    if test in ("FIXED", "PLUS5"):
        # Any unsold dust is disclosed and given no credit. Network XLM is marked separately.
        assert q["requested_xlm"] == trio[0]["input_xlm"]
        for n, fee in TRADE_EXAMPLES.items():
            row[f"net_at_{n}_order_fee_usdc"] = dec(
                D(q["bought_usdc"])
                - D(base["gross_target_usdc"])
                - fee * D(trio[0]["mid_usdc_per_xlm"]),
                8,
            )
    return row


def book_metrics(r, debt):
    check_url(r, "depth", dict(market=PAIR, depth=100, limit=500, step=STEP))
    b = r["data"]
    fields = dict(
        status="http_error" if r["http"] else "network_error",
        reason=b.get("error", ""),
        server_utc="",
        step="",
        best_bid_usdc_per_xlm="",
        best_ask_usdc_per_xlm="",
        mid_usdc_per_xlm="",
        spread_bp="",
        crossed="",
        bid_levels="",
        ask_levels="",
        bid_limit_hit="",
        ask_limit_hit="",
        backed_bid_xlm="",
        backed_bid_usdc="",
        backed_ask_xlm="",
        backed_ask_usdc="",
        bid_usdc_within_100bp_of_best="",
        ask_usdc_within_100bp_of_best="",
        bid_to_target_pct="",
        visible_bid_gap_usdc="",
    )
    if r["http"] != 200:
        return fields
    assert b["ledger"] > 0 and D(b["step"]) == D(STEP)
    ts = datetime.fromtimestamp(b["timestamp"], timezone.utc).isoformat().replace("+00:00", "Z")
    fields.update(status="ok", server_utc=ts, step=STEP)
    for side, cap, sign in [("bid", "Bid", -1), ("ask", "Ask", 1)]:
        raw = b["best" + cap]
        levels = [(D(p), D(x)) for p, x in b[side + "s"]]
        assert len(levels) <= 500 and all(p >= 0 and x > 0 for p, x in levels)
        assert all((u[0] - v[0]) * sign < 0 for u, v in zip(levels, levels[1:]))
        assert raw is not None or not levels
        qty = sum((x for p, x in levels), D(0))
        value = sum((p * x for p, x in levels), D(0))
        fields[side + "_levels"] = len(levels)
        fields[side + "_limit_hit"] = int(len(levels) == 500)
        fields["backed_" + side + "_xlm"] = dec(qty, 7)
        fields["backed_" + side + "_usdc"] = dec(value, 9)
        if raw is not None:
            best = D(raw)
            assert best > 0
            fields["best_" + side + "_usdc_per_xlm"] = raw
            near = sum(p * x for p, x in levels if (p - best) * sign * 100 <= best)
            fields[side + "_usdc_within_100bp_of_best"] = dec(near, 9)
        if side == "bid":
            fields.update(
                bid_to_target_pct=dec(value * 100 / debt),
                visible_bid_gap_usdc=dec(max(D(debt) - value, 0), 9),
            )
    if b["bestBid"] and b["bestAsk"]:
        bid, ask = D(b["bestBid"]), D(b["bestAsk"])
        mid = (bid + ask) / 2
        fields.update(
            mid_usdc_per_xlm=dec(mid, 11), spread_bp=dec((ask - bid) * BPS / mid), crossed=int(bid > ask)
        )
    return fields


def book_levels(r, w, d, file):
    if r["http"] != 200:
        return
    for side in ("bid", "ask"):
        x = y = D(0)
        for i, (price, quantity) in enumerate(r["data"][side + "s"], 1):
            value = D(price) * D(quantity)
            x += D(quantity)
            y += value
            yield dict(
                window=w,
                debt_usdc=d,
                axis_ledger=r["data"]["ledger"],
                depth_utc=r["ended"],
                side=side,
                level=i,
                price_usdc_per_xlm=price,
                quantity_xlm=quantity,
                value_usdc=dec(value, 12),
                cumulative_xlm=dec(x, 7),
                cumulative_usdc=dec(y, 12),
                raw_file=file,
            )


def matched_rows(t, quotes, depth):
    indexed = {(r["window"], r["debt_usdc"], r["scope"]): r for r in quotes if r["test"] == "OUT"}
    books = {(r["window"], r["debt_usdc"]): r for r in depth}
    ui = {(r["window"], r["debt_usdc"], r["venue"]): r for r in t["quotes"] if r["test"] == "OUT"}
    for ref in t["exact_out"]:
        k = ref["window"], ref["debt_usdc"]
        a = indexed.get((*k, "routed"), {})
        b = indexed.get((*k, "direct"), {})
        book = books.get(k, {})
        row = {
            key: ref[key]
            for key in (
                "window",
                "debt_usdc",
                "horizon_utc",
                "ledger",
                "classic_xlm",
                "soroban_only_xlm",
                "all_routes_xlm",
                "overlap",
            )
        }
        row.update(
            classic_spread_bp=ref["spread_bp"],
            stable_horizon=ref["stable_horizon"],
            soroban_only_end_utc=ui[(*k, V[1])]["end_utc"],
            all_routes_end_utc=ui[(*k, V[2])]["end_utc"],
            soroban_only_platform=ui[(*k, V[1])]["platform"],
            all_routes_platform=ui[(*k, V[2])]["platform"],
            sampled=int(bool(a)),
            routed_status=a.get("status", "not_sampled"),
            direct_status=b.get("status", "not_sampled"),
            depth_status=book.get("status", "not_sampled"),
            routed_xlm=a.get("sold_xlm", ""),
            direct_xlm=b.get("sold_xlm", ""),
            routed_extra_vs_classic_bp=a.get("extra_vs_classic_exact_out_bp", ""),
            direct_extra_vs_classic_bp=b.get("extra_vs_classic_exact_out_bp", ""),
            axis_spread_bp=book.get("spread_bp", ""),
            backed_bid_xlm=book.get("backed_bid_xlm", ""),
            backed_bid_usdc=book.get("backed_bid_usdc", ""),
            bid_to_target_pct=book.get("bid_to_target_pct", ""),
            visible_bid_gap_usdc=book.get("visible_bid_gap_usdc", ""),
            routed_end_utc=a.get("end_utc", ""),
            direct_end_utc=b.get("end_utc", ""),
            depth_end_utc=book.get("end_utc", ""),
            axis_ledger=a.get("axis_ledger", ""),
            direct_ledger=b.get("axis_ledger", ""),
            depth_ledger=book.get("axis_ledger", ""),
            all_time_matched="",
            same_ledger_as_horizon="",
            max_gap_sec="",
            max_ledger_difference="",
            axis_raw_file=a.get("raw_file", ""),
            paired_raw_file=ref["raw_file"],
        )
        if a:
            responses = a, b, book
            row["max_gap_sec"] = dec(max(D(x["max_gap_sec"]) for x in responses), 4)
            row["all_time_matched"] = int(all(x["time_matched"] for x in responses))
            if all(x["axis_ledger"] for x in responses):
                gap = max(abs(x["axis_minus_horizon_ledgers"]) for x in responses)
                row["same_ledger_as_horizon"] = int(gap == 0)
                row["max_ledger_difference"] = gap
        yield row


def med(rows, k, places):
    seq = [D(r[k]) for r in rows if r[k] != ""]
    return dec(median(seq), places) if seq else ""


def summary(rows, d):
    allrows = [r for r in rows if r["debt_usdc"] == d]
    sample = [r for r in allrows if r["sampled"]]
    joint = [r for r in sample if r["all_time_matched"]]
    result = dict(
        debt_usdc=d,
        not_sampled_n=len(allrows) - len(sample),
        sampled_n=len(sample),
        matched_n=len(joint),
        same_ledger_n=sum(r["same_ledger_as_horizon"] == 1 for r in sample),
        matched_same_ledger_n=sum(r["same_ledger_as_horizon"] == 1 for r in joint),
        matched_same_ledger_both_unfeasible_n=sum(
            r["same_ledger_as_horizon"] == 1 and r["routed_status"] == r["direct_status"] == "unfeasible"
            for r in joint
        ),
    )
    for k in ("routed", "direct"):
        for status in ("success", "unfeasible", "rejected"):
            result[k + "_" + status + "_n"] = sum(r[k + "_status"] == status for r in sample)
        result[k + "_errors_n"] = sum(r[k + "_status"].endswith("_error") for r in sample)
        result[k + "_matched_success_n"] = sum(r[k + "_status"] == "success" for r in joint)
        result[k + "_xlm"] = med(joint, k + "_xlm", 7)
        result[k + "_extra_vs_classic_bp"] = med(joint, k + "_extra_vs_classic_bp", 6)
    for k in (
        "classic_xlm",
        "soroban_only_xlm",
        "all_routes_xlm",
        "backed_bid_xlm",
        "backed_bid_usdc",
        "visible_bid_gap_usdc",
        "bid_to_target_pct",
        "classic_spread_bp",
        "axis_spread_bp",
    ):
        result[k] = med(joint, k, 6 if k.endswith(("_bp", "_pct")) else 7)
    return result


def control_rows(quotes):
    """Track repeated public order references. The API can list unused spares."""
    previous = {}
    for r in quotes:
        control = r["test"] == "CONTROL"
        if not control and not (r["test"] == "HALF" and r["debt_usdc"] == 50):
            continue
        prior = previous.get(r["test"])
        ids = set()
        if r["hops"] == 1:
            response = read(ROOT / r["raw_file"])["axis"]["control" if control else "routed"]["data"]
            ids = set(response["paths"][0]["path"][0]["orders"])
        compare = bool(prior and prior[1] and ids)
        yield dict(
            window=r["window"],
            size_usdc=r["requested_usdc"],
            scope=r["scope"],
            end_utc=r["end_utc"],
            axis_ledger=r["axis_ledger"],
            status=r["status"],
            sold_xlm=r["sold_xlm"],
            selected_path=r["selected_path"],
            listed_ids_including_spares=len(ids) if ids else "",
            previous_window=prior[0] if prior else "",
            ids_in_both_lists=len(ids & prior[1]) if compare else "",
            same_id_set=int(ids == prior[1]) if compare else "",
            extra_vs_classic_bp=r["extra_vs_classic_exact_out_bp"],
            axis_shortfall_vs_bid_bp=r["axis_shortfall_vs_bid_bp"],
            axis_shortfall_vs_mid_bp=r["axis_shortfall_vs_mid_bp"],
            raw_file=r["raw_file"],
        )
        previous[r["test"]] = (r["window"], ids)


def per_window(comparison, controls):
    """Keep the repeated observations within each window distinguishable from new windows."""
    earlier = None
    for window in sorted({r["window"] for r in comparison if r["sampled"]}):
        group = [r for r in comparison if r["window"] == window]
        matched = [r for r in group if r["all_time_matched"]]
        (ctrl,) = [r for r in controls if r["window"] == window and r["size_usdc"] == "10.0000000"]
        first = min(r["routed_end_utc"] for r in group)
        last = max(r["routed_end_utc"] for r in group)
        books = [D(r["backed_bid_usdc"]) for r in matched]
        yield dict(
            window=window,
            first_routed_utc=first,
            last_routed_utc=last,
            hours_since_prior_window=dec(elapsed(earlier, first) / 3600, 4) if earlier else "",
            nominal_sizes=len(group),
            matched=len(matched),
            same_ledger_matched=sum(r["same_ledger_as_horizon"] == 1 for r in matched),
            max_matched_gap_sec=max((D(r["max_gap_sec"]) for r in matched), default=""),
            direct_success_n=sum(r["direct_status"] == "success" for r in group),
            routed_success_n=sum(r["routed_status"] == "success" for r in group),
            both_unfeasible_n=sum(
                r["routed_status"] == r["direct_status"] == "unfeasible" for r in group
            ),
            status_errors_n=sum(
                r[k + "_status"] not in ("success", "unfeasible")
                for r in group
                for k in ("direct", "routed")
            ),
            low_backed_bid_usdc=min(books, default=""),
            median_backed_bid_usdc=med(matched, "backed_bid_usdc", 9),
            high_backed_bid_usdc=max(books, default=""),
            median_backed_bid_xlm=med(matched, "backed_bid_xlm", 7),
            median_axis_spread_bp=med(matched, "axis_spread_bp", 6),
            median_classic_spread_bp=med(matched, "classic_spread_bp", 6),
            control_10_status=ctrl["status"],
            same_as_prior_10_order_ids=ctrl["same_id_set"],
        )
        earlier = first


def axis_tables(t):
    joint = {w["window"] for w in t["windows"] if (RAW / "axis" / w["window"]).is_dir()}
    if not joint:
        return {}
    for w in joint:
        assert {p.name for p in (RAW / "axis" / w).glob("*.json.gz")} == {
            p.name for p in (RAW / w).glob("*.json.gz")
        }
    trio = {(r["raw_file"], r["venue"]): r for r in t["quotes"]}
    base = {(r["window"], r["debt_usdc"]): r for r in t["dealer"] if r["venue"] == V[0]}
    quotes, depth, levels = [], [], []
    for audit in t["audit"]:
        w, d = audit["window"], audit["debt_usdc"]
        if w not in joint:
            continue
        rel = audit["raw_file"]
        source = rel.replace("raw/", "raw/axis/", 1)
        raw = read(ROOT / source)
        plan = read(ROOT / rel)["plan"]
        assert raw["plan"] == plan
        group = [trio[rel, v] for v in V]
        names = ["routed"]
        if plan["kind"] == "OUT":
            names += ["direct", "depth"]
            if plan["index"] == 1:
                names.append("control")
        assert set(raw["axis"]) == set(names)
        for name in names:
            r = raw["axis"][name]
            if name == "depth":
                depth.append(
                    dict(
                        window=w,
                        debt_usdc=d,
                        **book_metrics(r, d),
                        **timing(r, group),
                        source=r["url"],
                        raw_file=source,
                        paired_raw_file=rel,
                    )
                )
                levels.extend(book_levels(r, w, d, source))
            else:
                quotes.append(
                    quote_row(name, r, group, base[w, d], plan, source, raw["axis"].get("depth"))
                )
    comparison = list(matched_rows(t, quotes, depth))
    controls = list(control_rows(quotes))
    out = dict(
        axis_quotes=quotes,
        axis_depth=depth,
        axis_comparison=comparison,
        axis_controls=controls,
        axis_windows=list(per_window(comparison, controls)),
        axis_summary=[summary(comparison, d) for d in SIZES],
    )
    if levels:
        out["axis_levels"] = levels
    return out
