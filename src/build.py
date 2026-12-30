"""Rebuild all analytical CSV files offline. Prices use integer on-chain units or Decimal."""

from __future__ import annotations

import argparse
import csv
from collections import defaultdict
from decimal import Decimal as Dec
from fractions import Fraction
from functools import lru_cache
from pathlib import Path
from statistics import median

from axis import axis_tables
from market import (
    BPS,
    CYCLE,
    GUARD,
    RAW,
    ROOT,
    SIZES,
    A,
    Inputs,
    Pair,
    S,
    Stage,
    V,
    atom,
    ceil,
    ceiling,
    costs,
    dec,
    delta_bps,
    elapsed,
    fmt,
)

CASE = {s["name"]: s for s in A["cases"]}
BASE = CASE["base"]
assert BASE == {"name": "base", "hours": "6", "apr": "pool", "rebalance_bps": "1"}


def csv_write(path, rows):
    assert rows and all(list(row) == list(rows[0]) for row in rows), path
    with path.open("w", newline="", encoding="utf8") as f:
        w = csv.DictWriter(f, fieldnames=rows[0], lineterminator="\n")
        w.writeheader()
        w.writerows(rows)


def key(p):
    return dict(
        window=p.ctx.win,
        debt_usdc=p.size,
        horizon_utc=p.classic.end,
        ledger=p.ledger,
        book_ledger=p.book.ledger,
    )


def quote_records(p):
    for v in V:
        q = p.quotes[v]
        jump = p.h["url"] if v == V[0] else p.ctx.meta["app"]
        yield dict(
            **key(p),
            test=p.kind,
            venue=v,
            direction="XLM to USDC",
            method=(
                ("strict-receive" if p.mode == "out" else "strict-send")
                if v == V[0]
                else "EXACT_" + p.mode.upper()
            ),
            input_xlm=fmt(q.x),
            output_usdc=fmt(q.y),
            price_usdc_per_xlm=dec(q.vwap, 11),
            route=q.route,
            family=q.family,
            platform=q.platform,
            ui_price_impact_text=q.ui_impact,
            bid_usdc_per_xlm=dec(p.book.bid, 11),
            mid_usdc_per_xlm=dec(p.book.mid, 11),
            shortfall_vs_bid_bp=dec(-delta_bps(q.vwap, p.book.bid)),
            shortfall_vs_mid_bp=dec(-delta_bps(q.vwap, p.book.mid)),
            hedge_fee_xlm=fmt(p.ctx.hedge(q)),
            start_utc=q.start,
            end_utc=q.end,
            source=jump,
            raw_file=p.file,
        )


def audit_row(p):
    return dict(
        **key(p),
        test=p.kind,
        window_start_utc=p.start,
        window_end_utc=p.end,
        duration_sec=dec(p.span, 3),
        max_classic_to_ui_midpoint_sec=dec(p.gap_sec, 4),
        ledger_before=p.ledger_list[0],
        ledger_middle=p.ledger_list[1],
        ledger_after=p.ledger_list[2],
        chosen_path=p.ref,
        chosen_book=p.bookref,
        aligned_ledger=int(p.aligned),
        amounts_unit="XLM" if p.mode == "out" else "USDC",
        **{f"classic_{tag}": fmt(q.x if p.mode == "out" else q.y) for tag, q in p.bracket.items()},
        horizon_range_bp=dec(p.range_bps),
        stable_horizon=int(p.stable),
        book_minus_horizon_atoms=p.bid_residual,
        classic_minus_horizon_atoms=p.residual,
        reproduced_by=p.match,
        pool_state_known=int(p.book.lp is not None),
        pool_last_change=p.book.lp.last_change if p.book.lp else "",
        pool_observed=p.book.lp.observed if p.book.lp else "",
        pool_reserve_xlm=fmt(p.book.lp.x) if p.book.lp else "",
        pool_reserve_usdc=fmt(p.book.lp.y) if p.book.lp else "",
        pool_evidence=p.book.lp.source if p.book.lp else "",
        replay_unit="0.0000001 XLM" if p.mode == "out" else "0.0000001 USDC",
        replicated_10_atoms=int(p.replicated),
        paths_returned=len(p.h["data"]["_embedded"]["records"]),
        book_depth_usdc=fmt(p.book.depth),
        first_scope=p.app[0].venue,
        second_scope=p.app[1].venue,
        route_overlap=p.label(),
        shared_soroban_platforms=p.shared(),
        raw_file=p.file,
    )


def exact_out(p):
    b = p.book
    h, s, a = (p.quotes[v] for v in V)
    xs = [q.x for q in p.bracket.values()]
    return dict(
        **key(p),
        classic_xlm=fmt(h.x),
        classic_reproduced_by=p.match,
        soroban_only_xlm=fmt(s.x),
        all_routes_xlm=fmt(a.x),
        all_routes_family=a.family,
        overlap=p.label(),
        shared_soroban_platforms=p.shared(),
        soroban_only_path=s.route,
        all_routes_path=a.route,
        soroban_extra_vs_classic_bp=dec(delta_bps(s.x, h.x)),
        all_extra_vs_classic_bp=dec(delta_bps(a.x, h.x)),
        soroban_extra_vs_costliest_classic_bp=dec(delta_bps(s.x, max(xs))),
        soroban_extra_vs_cheapest_classic_bp=dec(delta_bps(s.x, min(xs))),
        soroban_cheaper_all_3=int(s.x < min(xs)),
        soroban_costlier_all_3=int(s.x > max(xs)),
        all_cheaper_all_3=int(a.x < min(xs)),
        all_costlier_all_3=int(a.x > max(xs)),
        best_bid_usdc_per_xlm=dec(b.bid, 11),
        best_ask_usdc_per_xlm=dec(b.ask, 11),
        mid_usdc_per_xlm=dec(b.mid, 11),
        spread_bp=dec((b.ask - b.bid) * BPS / b.mid),
        top_bid_usdc=fmt(b.bids[0].usdc),
        book_levels=b.levels(p.D),
        classic_shortfall_vs_bid_bp=dec(-delta_bps(h.vwap, b.bid)),
        classic_shortfall_vs_mid_bp=dec(-delta_bps(h.vwap, b.mid)),
        soroban_shortfall_vs_mid_bp=dec(-delta_bps(s.vwap, b.mid)),
        all_shortfall_vs_mid_bp=dec(-delta_bps(a.vwap, b.mid)),
        bracket_range_bp=dec(p.range_bps),
        stable_horizon=int(p.stable),
        aligned_book=int(p.aligned),
        max_pair_gap_sec=dec(p.gap_sec, 4),
        raw_file=p.file,
    )


def stage_row(p, st):
    return dict(
        **key(p),
        sample=p.kind,
        synthetic_initial_xlm=fmt(st.initial),
        max_first_withdrawal_xlm=fmt(st.headroom),
        target_per_leg_usdc=fmt(p.D // 2),
        first_xlm=fmt(st.x1),
        second_xlm=fmt(st.x2),
        first_source=st.legs[0][0],
        second_source=st.legs[1][0],
        pool_state_known=int(st.book.lp is not None),
        one_sale_classic_xlm=fmt(st.once),
        one_sale_book_xlm=fmt(st.book.buy_bids(p.D)[0]),
        split_extra_xlm=fmt(st.one_shot_error),
        share_burn_loss_xlm=fmt(st.spent - st.x1 - st.x2),
        staged_wallet_fee_xlm=fmt(st.fee),
        staged_total_xlm=fmt(st.total),
        left_in_pool_xlm=fmt(st.val(st.s2)),
        guard_fee_xlm=fmt(GUARD["median"]),
        parity_cap_xlm=fmt(st.cap(GUARD["median"])),
        initial_hf=fmt(st.hf0),
        prepay_hf1=fmt(st.hf1),
        prepay_hf2=fmt(st.hf2),
        single_withdrawal_blocked=int(st.single_blocked),
        both_legs_pass=int(st.feasible),
        cash_and_utilization_pass=int(st.liquid),
        loan_mark_usdc_per_xlm=fmt(st.xprice),
        lower_share_payoff_gap_usdc=fmt(st.dust),
        two_share_payoffs_extra_usdc=fmt(st.share_tranche_excess),
        full_refill_sales_plus_fees_xlm=fmt(st.refilled),
        hypothetical_refill_saving_bp=dec((st.total - st.refilled) * st.book.mid * BPS / p.D),
        second_leg_10bp_loss_cost_usdc=dec(Dec(p.D // 2) * 10 / (BPS - 10) / S),
        raw_file=p.file,
    )


def gross_rows(p, st):
    ctx, D = p.ctx, p.D
    c = costs(ctx, D, BASE)
    assert c.gross(D) == p.amount
    cap = st.cap(c.guard)
    caps = []
    for book in p.books.values():
        other = st if book is p.book else Stage(p, book=book)
        assert other.feasible
        caps.append(other.cap(c.guard))
    for v in V:
        # The staging comparison is conditional on access to the direct XLM/USDC
        # market on both sides. The best routed threshold is in classic_routes.csv.
        q = p.direct if v == V[0] else p.quotes[v]
        assert q is not None, p.file + " lacks a direct GROSS observation"
        hedge = ctx.hedge(q)
        p0 = q.x + hedge
        assert st.available(p0, st.burn(p0)) and st.feasible
        # A single UI quote is held against three Classic staging opportunities.
        # Classic itself is repriced on each frozen ladder in this diagnostic.
        probes = (
            [b.buy(p.amount)[0] + hedge for b in p.books.values()] if v == V[0] else [p0] * len(caps)
        )
        flags = [x <= y for x, y in zip(probes, caps, strict=True)]
        # The two measures below use one and the same fresh bracket, never a prior OUT price.
        # A proportional inverse at a Soroban rate is deliberately not reported as a sale.
        yield dict(
            **key(p),
            venue=v,
            route_family=q.family,
            route=q.route,
            funding_apr_pct=dec(c.apr * 100, 5),
            funding_hours=c.hours,
            funding_usdc=fmt(c.fund),
            rebalance_bp_on_debt=c.rb_bps,
            rebalance_usdc=fmt(c.rb),
            transfer_usdc=fmt(c.fixed),
            gross_target_usdc=fmt(p.amount),
            input_for_target_xlm=fmt(q.x),
            hedge_fee_xlm=fmt(hedge),
            min_payout_xlm=fmt(p0),
            classic_book_min_xlm=fmt(p.book.buy_bids(p.amount)[0] + hedge) if v == V[0] else "",
            classic_book_minus_quote_atoms=p.direct_bid_residual if v == V[0] else "",
            classic_routed_min_xlm=fmt(p.book.buy(p.amount)[0] + hedge) if v == V[0] else "",
            classic_reproduced_by=p.direct_match if v == V[0] else "",
            pool_state_known=int(p.book.lp is not None),
            guard_fee_xlm=fmt(c.guard),
            borrower_cost_xlm=fmt(st.spend(p0) + c.guard),
            staged_classic_xlm=fmt(st.total),
            parity_cap_xlm=fmt(cap),
            payout_gap_xlm=fmt(p0 - cap),
            borrower_premium_usdc=dec(st.premium_usdc(p0, c.guard), 8),
            borrower_premium_bp=dec(st.premium_bp(p0, c.guard)),
            parity_possible=int(p0 <= cap),
            min_bracket_cap_xlm=fmt(min(caps)),
            max_bracket_cap_xlm=fmt(max(caps)),
            parity_on_all_3_books=int(all(flags)),
            parity_on_any_book=int(any(flags)),
            book_aligned=int(p.aligned),
            max_pair_gap_sec=dec(p.gap_sec, 4),
            horizon_range_bp=dec(p.range_bps),
            raw_file=p.file,
        )


def theory(p, st, sc):
    """Same frozen book for both parties. No flat-price extrapolation."""
    ctx, D, b = p.ctx, p.D, p.book
    c = costs(ctx, D, sc)
    hedge = ctx.classic
    cap = st.cap(c.guard)
    need = D + c.expenses
    gross = c.gross(D)
    pmin = b.buy(gross)[0] + hedge
    margin_goal = ceiling(D * Dec(A["target_margin_bps"]) / BPS)
    ptarget = b.buy(c.gross(D + margin_goal))[0] + hedge
    offer = cap + int(Dec(D) * 5 / BPS / b.mid)

    def pnl(x):
        return c.apply_loss(b.sell(x - hedge)) - need

    assert st.available(ptarget, st.burn(ptarget))
    assert pnl(pmin) >= 0 > pnl(pmin - 1)
    assert pnl(ptarget) >= margin_goal > pnl(ptarget - 1)
    assert (pnl(cap) >= 0) == (pmin <= cap)
    # Downside needed on stage two alone for the immediate atomic exit to cost the same.
    extra = st.spend(pmin) + c.guard - st.total
    loss_to_tie = Dec(extra) * BPS / (st.x2 + extra)
    return dict(
        **key(p),
        case=c.name,
        hours=c.hours,
        apr_pct=dec(c.apr * 100, 5),
        funding_usdc=fmt(c.fund),
        rebalance_bp=c.rb_bps,
        rebalance_usdc=fmt(c.rb),
        transfer_usdc=fmt(c.fixed),
        adverse_bp=c.loss_bps,
        gross_required_usdc=fmt(gross),
        hedge_fee_xlm=fmt(hedge),
        guard_fee_xlm=fmt(c.guard),
        staged_cost_xlm=fmt(st.total),
        max_payout_at_parity_xlm=fmt(cap),
        min_payout_xlm=fmt(pmin),
        min_payout_for_target_margin_xlm=fmt(ptarget),
        target_margin_bp=A["target_margin_bps"],
        parity_profit_usdc=fmt(pnl(cap)),
        parity_profit_bp=dec(Dec(pnl(cap)) * BPS / D),
        premium_at_break_even_xlm=fmt(extra),
        premium_at_break_even_usdc=dec(st.premium_usdc(pmin, c.guard), 8),
        premium_at_break_even_bp=dec(st.premium_bp(pmin, c.guard)),
        premium_for_target_margin_bp=dec(st.premium_bp(ptarget, c.guard)),
        borrower_plus5_payout_xlm=fmt(offer),
        profit_if_borrower_pays_5bp_usdc=fmt(pnl(offer)),
        profit_if_borrower_pays_5bp_bp=dec(Dec(pnl(offer)) * BPS / D),
        second_sale_adverse_to_tie_bp=dec(loss_to_tie),
        raw_file=p.file,
    )


def inventory(p, st):
    """Replenish USDC from XLM. Separate actual depth cost from the extra inventory assumption."""
    D, ctx, b = p.D, p.ctx, p.book
    c = costs(ctx, D, BASE)
    need = c.gross(D)
    cap = st.cap(c.guard)
    sale = cap - ctx.classic
    value = b.sell(sale)
    needed_rate = Dec(need) / sale
    # Hypothetical netting. Value a fraction of required USDC at the exact
    # bid/ask midpoint and pay the remaining amount by consuming Classic depth.
    bid = b.bids[0]
    px = (Fraction(bid.n, bid.d) + b.ask_fraction) / 2

    def cash_cost(y):
        return ceil(y * px.denominator, px.numerator)

    def charge(y):
        return cash_cost(y) + (b.buy(need - y)[0] if y < need else 0) + ctx.classic

    clear = cash_cost(need)
    first = next((i for i in range(1001) if charge(ceil(need * i, 1000)) <= cap), None)
    crossed = ceil(need * first, 1000) if first is not None else None
    base_cost = b.buy(need)[0]
    return dict(
        **key(p),
        target_usdc=fmt(need),
        parity_payout_xlm=fmt(cap),
        sale_net_of_network_xlm=fmt(sale),
        classic_sale_at_cap_usdc=fmt(value),
        achieved_rate=dec(Dec(value) / sale, 11),
        required_rate=dec(needed_rate, 11),
        required_price_improvement_bp=dec(delta_bps(need, value)),
        mid_usdc_per_xlm=dec(b.mid, 11),
        funding_usdc=fmt(c.fund),
        additional_rebalance_usdc=fmt(c.rb),
        fee_at_mid_usdc=dec(ctx.classic * b.mid / S, 9),
        spread_cost_at_target_usdc=dec(Dec(need) * (b.mid / b.bid - 1) / S, 9),
        depth_cost_at_target_usdc=dec((b.buy_bids(need)[0] - Dec(need) / b.bid) * b.mid / S, 9),
        classic_pool_saving_usdc=dec((b.buy_bids(need)[0] - base_cost) * b.mid / S, 9),
        total_swap_shortfall_at_mid_usdc=dec((base_cost * b.mid - need) / S, 9),
        net_at_cap_usdc=fmt(value - need),
        net_at_cap_if_all_at_mid_usdc=fmt(sale * px.numerator // px.denominator - need),
        full_mid_input_xlm=fmt(clear),
        mid_share_step_pct="0.1",
        first_mid_share_to_cover_pct=dec(Dec(first) / 10, 1) if first is not None else "",
        matched_flow_usdc=fmt(crossed) if crossed is not None else "",
        cost_with_matched_flow_xlm=fmt(charge(crossed)) if crossed is not None else "",
        raw_file=p.file,
    )


def classic_control(p, st):
    """Keep the original order book benchmark and quantify the effect of Classic pools."""
    D, ctx, b = p.D, p.ctx, p.book
    c = costs(ctx, D, BASE)
    control = Stage(p, book=b.bids_only())
    need = c.gross(D)
    cap = st.cap(c.guard)
    dealer = b.buy(need)[0] + ctx.classic
    bid_dealer = b.buy_bids(need)[0] + ctx.classic
    bid_cap = control.cap(c.guard)
    # A dealer can also use two sequential Classic operations. Pay for both.
    two = b.route(D // 2, need - D // 2)
    twocost = sum(x for _, x in two) + 2 * ctx.classic
    best = min(dealer, twocost)
    assert control.feasible and st.feasible and st.available(best, st.burn(best))
    return dict(
        **key(p),
        pool_state_known=int(b.lp is not None),
        classic_reproduced_by=p.match,
        first_source=st.legs[0][0],
        second_source=st.legs[1][0],
        bid_only_stage_xlm=fmt(control.total),
        routed_stage_xlm=fmt(st.total),
        bid_only_cap_xlm=fmt(bid_cap),
        routed_cap_xlm=fmt(cap),
        bid_only_min_xlm=fmt(bid_dealer),
        quoted_min_xlm=fmt(p.classic.x + ctx.classic),
        routed_min_xlm=fmt(dealer),
        bid_only_premium_bp=dec(control.premium_bp(bid_dealer, c.guard)),
        routed_premium_bp=dec(st.premium_bp(dealer, c.guard)),
        bid_only_profit_at_cap_usdc=fmt(b.sell_bids(bid_cap - ctx.classic) - need),
        routed_profit_at_cap_usdc=fmt(b.sell(cap - ctx.classic) - need),
        mixed_basis_can_mislead=int((dealer <= bid_cap) != (dealer <= cap)),
        two_operation_min_xlm=fmt(twocost),
        two_first_source=two[0][0],
        two_second_source=two[1][0],
        best_one_or_two_min_xlm=fmt(best),
        best_one_or_two_premium_bp=dec(st.premium_bp(best, c.guard)),
        best_one_or_two_meets_cap=int(best <= cap),
        raw_file=p.file,
    )


def mixed(p, D, st):
    """Separate markets, one half per market. Hold Soroban output fixed and vary the Classic remainder."""
    assert p.amount == D // 2 and D % 2 == 0 and st.D == D
    ctx, b = p.ctx, p.book
    c = costs(ctx, D, BASE)
    a = p.quotes[V[1]]
    assert a.y == D // 2 and a.family == "Soroban"
    x1 = b.buy(D // 2)[0]
    x2 = a.x
    s1 = st.init_shares - st.burn(x1)
    s2 = s1 - st.burn(x2)
    hf1, hf2 = st.hf(s1, D), st.hf(s2, D // 2)
    ok = (
        min(hf1, hf2) >= 10_000_100
        and st.effective(s2) >= st.minimum
        and st.available(x1 + x2, st.init_shares - s2)
    )
    fee = 2 * CYCLE + ctx.classic + ctx.soroban
    split = st.initial - st.val(s2) + fee
    direct = b.buy(c.gross(D))[0] + ctx.classic
    both = b.buy(c.gross(D) - D // 2)[0] + x2 + ctx.classic + ctx.soroban
    stage = min(st.total, split) if ok else st.total
    best = min(direct, both)
    assert st.available(best, st.burn(best))

    def bp(t):
        return dec(Dec(t) * b.mid * BPS / D)

    return dict(
        window=ctx.win,
        debt_usdc=D // S,
        horizon_utc=p.classic.end,
        ledger=p.ledger,
        half_usdc=D // S // 2,
        first_classic_xlm=fmt(x1),
        second_soroban_xlm=fmt(x2),
        soroban_route=a.route,
        mixed_hf1=fmt(hf1),
        mixed_hf2=fmt(hf2),
        mixed_pass=int(ok),
        stage_classic_xlm=fmt(st.total),
        stage_mixed_xlm=fmt(split),
        mixed_minus_classic_bp=bp(split - st.total),
        dealer_classic_min_xlm=fmt(direct),
        dealer_mixed_min_xlm=fmt(both),
        borrower_best="Split" if stage < st.total else "Classic",
        dealer_best="Split" if best < direct else "Classic",
        best_stage_xlm=fmt(stage),
        best_dealer_borrower_cost_xlm=fmt(st.spend(best) + c.guard),
        best_premium_bp=bp(st.spend(best) + c.guard - stage),
        raw_file=p.file,
    )


def delay_test(pairs):
    """Reprice a firm payout and a staged second sale on later observed Classic ladders.

    All six debts use the same event times. Nothing here is an additional API quote.
    """
    available = sorted(
        ((b.end, p.file, tag, p, b.bids_only()) for p in pairs.values() for tag, b in p.books.items()),
        key=lambda x: x[:3],
    )
    start, src, tag0, p0, b0 = available[0]
    ctx = p0.ctx
    for delay in (0, 15, 30, 60):
        trial = next((r for r in available if elapsed(start, r[0]) >= delay), None)
        if trial is None:
            continue
        end, ref, tag1, p1, b1 = trial
        gap = elapsed(start, end)
        for d in SIZES:
            D = d * S
            c = costs(ctx, D, BASE)
            st = Stage(p0, D, b0)
            later = Stage(p1, D, b1)
            assert st.feasible and st.ctx is later.ctx
            cap = st.cap(c.guard)
            p5 = cap + int(Dec(D) * 5 / BPS / b0.mid)
            need = c.gross(D)
            minimum = b0.buy(need)[0] + ctx.classic

            def net(x):
                return b1.sell(x - ctx.classic) - need

            # Hold the original shares and first withdrawal. For the later half,
            # reserve D/2 at the top of the new book to proxy the first sale.
            second = later.x2
            final = st.s1 - st.burn(second)
            prepay_hf = later.hf(final, D // 2)
            good = (
                prepay_hf >= atom(A["min_hf"])
                and later.effective(final) >= st.minimum
                and st.available(st.x1 + second, st.init_shares - final)
            )
            stage = st.initial - st.val(final) + st.fee
            refill = st.initial - st.val(st.s1 - st.burn(later.x1)) + st.fee
            premium = st.spend(p5) + c.guard - stage
            if delay == 0:
                assert net(minimum) >= 0 > net(minimum - 1)
                assert st.total == stage and st.refilled == refill and good
            yield dict(
                window=ctx.win,
                debt_usdc=d,
                delay_target_sec=delay,
                delay_observed_sec=dec(gap, 3),
                within_15s_of_target=int(gap <= delay + 15),
                initial_utc=start,
                later_utc=end,
                first_book_ledger=b0.ledger,
                later_book_ledger=b1.ledger,
                first_mid=dec(b0.mid, 11),
                later_mid=dec(b1.mid, 11),
                mid_change_bp=dec(delta_bps(b1.mid, b0.mid)),
                payout_at_initial_be_xlm=fmt(minimum),
                net_at_initial_be_usdc=fmt(net(minimum)),
                payout_at_initial_plus5_xlm=fmt(p5),
                net_at_initial_plus5_usdc=fmt(net(p5)),
                net_at_initial_plus5_bp=dec(Dec(net(p5)) * BPS / D),
                first_sale_xlm=fmt(st.x1),
                second_sale_conservative_xlm=fmt(second),
                staged_start_xlm=fmt(st.total),
                staged_later_xlm=fmt(stage),
                staged_later_with_full_refill_xlm=fmt(refill),
                hf_before_final_payoff=fmt(prepay_hf),
                staged_second_leg_pass=int(good),
                borrower_premium_vs_later_stage_bp=dec(Dec(premium) * b0.mid * BPS / D),
                borrower_saves_and_dealer_gains=int(good and premium < 0 and net(p5) > 0),
                first_raw=src,
                first_sample=tag0,
                later_raw=ref,
                later_sample=tag1,
            )


def sales(p, ref, st):
    """Sell all XLM, then mark the separate network-fee balance at that bracket's midpoint."""
    D, ctx = p.D, p.ctx
    c = costs(ctx, D, BASE)
    fee_estimate = st.ctx.stage_fee
    locked_profit = locked_bp = initial_premium = initial_cap = ""
    if p.kind == "PLUS5":
        q0 = ref.middle.x
        assert p.amount == q0 + fee_estimate - c.guard + ceil(q0 * 5, BPS)
        # Revalue that exact PLUS5 amount against the book at its pricing anchor.
        # The input always derives from the central Horizon observation.
        if ref.middle.x == ref.classic.x and ref.aligned and ref.ledger == ref.ledger_list[1]:
            staging_at_lock = Stage(ref)
            initial_premium = dec(staging_at_lock.premium_bp(p.amount, c.guard))
            initial_cap = fmt(staging_at_lock.cap(c.guard))
            pnl_at_lock = ref.book.sell(p.amount) - D - c.expenses - ctx.classic * ref.book.mid
            locked_profit, locked_bp = dec(pnl_at_lock / S, 8), dec(pnl_at_lock * BPS / D)
    for v in V:
        q = p.quotes[v]
        fee = ctx.hedge(q)
        mark = Dec(fee) * p.book.mid
        pnl = q.y - D - c.expenses - mark
        if p.kind == "FIXED":
            ref_time = read_initial_times()[p.size]
        else:
            ref_time = ref.middle.end
        yield dict(
            **key(p),
            test=p.kind,
            venue=v,
            family=q.family,
            route=q.route,
            classic_reproduced_by=p.match if v == V[0] else "",
            all_routes_overlap=p.label(),
            shared_soroban_platforms=p.shared(),
            fixed_payout_xlm=fmt(q.x),
            quoted_usdc=fmt(q.y),
            vs_debt_usdc=fmt(q.y - D),
            vs_classic_same_input_bp=dec(delta_bps(q.y, p.classic.y)),
            funding_usdc=fmt(c.fund),
            rebalance_usdc=fmt(c.rb),
            hedge_fee_xlm=fmt(fee),
            hedge_fee_mark_usdc=dec(mark / S, 9),
            net_profit_usdc=dec(pnl / S, 8),
            net_profit_bp=dec(pnl * BPS / D),
            net_profit_after_10bp_move_usdc=dec((pnl - Dec(q.y) / 1000) / S, 8),
            initial_staged_cap_xlm=initial_cap,
            premium_at_lock_vs_stage_bp=initial_premium,
            classic_net_at_lock_usdc=locked_profit if v == V[0] else "",
            classic_net_at_lock_bp=locked_bp if v == V[0] else "",
            net_change_from_lock_bp=dec((pnl - pnl_at_lock) * BPS / D)
            if v == V[0] and locked_bp
            else "",
            pricing_anchor_utc=ref_time,
            quote_utc=q.end,
            time_from_anchor_sec=dec(elapsed(ref_time, q.end), 3),
            contemporaneous_staged_xlm=fmt(st.total),
            premium_at_sale_vs_stage_bp=dec(st.premium_bp(q.x, c.guard)),
            bracket_range_bp=dec(p.range_bps),
            stable_horizon=int(p.stable),
            raw_file=p.file,
        )


@lru_cache(maxsize=1)
def read_initial_times():
    from market import read

    return dict(
        zip(
            SIZES, [r["ended"] for r in read(RAW / "w01" / "context.json")["strictReceive"]], strict=True
        )
    )


def window_row(ctx, rows):
    m, u = ctx.meta, ctx.pool["U"]
    start, end = min(p.start for p in rows), max(p.end for p in rows)
    first, last = min(min(p.ledger_list) for p in rows), max(max(p.ledger_list) for p in rows)
    inp = m["rpc"]["stats"]["result"]
    return dict(
        window=ctx.win,
        start_utc=start,
        end_utc=end,
        duration_sec=dec(elapsed(start, end), 3),
        first_horizon_ledger=first,
        last_horizon_ledger=last,
        pool_ledger=ctx.pool["ledger"],
        pool_utc=m["header"]["data"]["closed_at"],
        reserve_last_change_utc_epoch=u["data"]["last_time"],
        pool_status=ctx.pool["config"]["status"],
        usdc_utilization_pct=dec(Dec(ctx.util) * 100 / S, 5),
        borrow_apr_pct=dec(Dec(ctx.apr) * 100 / S, 5),
        funding_six_hours_bp=dec(Dec(ctx.apr) * BPS * 6 / S / 8760),
        fee_ledger=inp["latestLedger"],
        classic_inclusion_p50_xlm=fmt(ctx.classic),
        soroban_inclusion_p50_xlm=fmt(ctx.soroban_inc),
        assumed_soroban_resource_xlm=A["soroban_resource_xlm_per_swap"],
        xlm_pool_cash=fmt(ctx.pool["X"]["cash"]),
        usdc_pool_cash=fmt(u["cash"]),
        public_quote_triplets=len(rows),
        stable_brackets=sum(p.stable for p in rows),
        aligned_books=sum(p.aligned for p in rows),
        max_gap_sec=dec(max(p.gap_sec for p in rows), 4),
        raw_file=f"raw/{ctx.win}/context.json",
    )


def groups(t, name, size, **sel):
    return [x for x in t[name] if x["debt_usdc"] == size and all(x[k] == v for k, v in sel.items())]


def med(rows, col, places=6):
    return dec(median(Dec(x[col]) for x in rows), places)


def robustness(t, d):
    """Keep the latest start in a 90-minute interval, then work backward through time."""
    out = groups(t, "exact_out", d)
    keep = []
    for w in reversed(t["windows"]):
        if not keep or elapsed(w["start_utc"], keep[-1]["start_utc"]) >= 5400:
            keep.append(w)
    selected = {w["window"] for w in keep} if len(out) >= 3 else set()
    samples = [("all", out), ("spaced", [r for r in out if r["window"] in selected])]
    for design, rows in samples:
        if not rows:
            continue
        windows = {r["window"] for r in rows}
        stable = [r for r in rows if r["stable_horizon"]]
        sdex = [r for r in stable if r["all_routes_family"] == V[0]]
        gross = [r for r in groups(t, "dealer", d, venue=V[1]) if r["window"] in windows]
        base = [r for r in groups(t, "scenarios", d, case="base") if r["window"] in windows]
        plus = [r for r in groups(t, "exact_in", d, test="PLUS5", venue=V[0]) if r["window"] in windows]
        cheap = sum(r["soroban_cheaper_all_3"] for r in rows)
        costly = sum(r["soroban_costlier_all_3"] for r in rows)
        yield dict(
            sample=design,
            debt_usdc=d,
            n=len(rows),
            first=min(windows),
            last=max(windows),
            median_soroban_extra_bp=med(rows, "soroban_extra_vs_classic_bp"),
            median_all_routes_extra_bp=med(rows, "all_extra_vs_classic_bp"),
            classic_cheaper_all_3_n=costly,
            soroban_cheaper_all_3_n=cheap,
            sign_ambiguous_or_tied_n=len(rows) - cheap - costly,
            stable_n=len(stable),
            stable_soroban_extra_bp=med(stable, "soroban_extra_vs_classic_bp") if stable else "",
            stable_sdex_via_soroswap_n=len(sdex),
            stable_sdex_extra_bp=med(sdex, "all_extra_vs_classic_bp") if sdex else "",
            all_routes_same_soroban_split_n=sum(x["overlap"] == "Same Soroban split" for x in rows),
            all_routes_other_split_with_shared_venue_n=sum(
                x["overlap"] == "Different split with shared venue" for x in rows
            ),
            all_routes_classic_n=sum(x["all_routes_family"] == V[0] for x in rows),
            soroban_covers_staged_cap_n=sum(r["parity_possible"] for r in gross),
            soroban_covers_all_3_caps_n=sum(r["parity_on_all_3_books"] for r in gross),
            median_classic_premium_bp=med(base, "premium_at_break_even_bp"),
            median_classic_at_parity_usdc=med(base, "parity_profit_usdc", 7),
            plus5_requoted_median_bp=med(plus, "net_profit_bp"),
            plus5_requoted_profitable_n=sum(Dec(r["net_profit_usdc"]) > 0 for r in plus),
            largest_nominal_bracket_bp=dec(max(Dec(r["bracket_range_bp"]) for r in rows)),
            largest_gap_sec=dec(max(Dec(r["max_pair_gap_sec"]) for r in rows), 4),
        )


def summarize(t, d):
    q = groups(t, "exact_out", d)
    e = groups(t, "scenarios", d, case="base")
    a = groups(t, "dealer", d, venue=V[0])
    s = groups(t, "dealer", d, venue=V[1])
    r = groups(t, "dealer", d, venue=V[2])
    z = groups(t, "exact_in", d, test="PLUS5", venue=V[0])
    f = groups(t, "exact_in", d, test="FIXED", venue=V[0])
    split = groups(t, "split", d)
    inv = groups(t, "inventory", d)
    assert len({len(v) for v in (q, e, a, s, r, z, f, split, inv)}) == 1
    assert all(
        x["min_payout_xlm"] == y["min_payout_xlm"]
        or abs(Dec(x["min_payout_xlm"]) - Dec(y["min_payout_xlm"])) <= Dec("0.0000010")
        for x, y in zip(e, a)
    )
    return dict(
        debt_usdc=d,
        windows=len(q),
        classic_xlm=med(q, "classic_xlm", 7),
        soroban_only_xlm=med(q, "soroban_only_xlm", 7),
        all_routes_xlm=med(q, "all_routes_xlm", 7),
        classic_shortfall_bid_bp=med(q, "classic_shortfall_vs_bid_bp"),
        classic_shortfall_mid_bp=med(q, "classic_shortfall_vs_mid_bp"),
        soroban_extra_bp=med(q, "soroban_extra_vs_classic_bp"),
        all_routes_extra_bp=med(q, "all_extra_vs_classic_bp"),
        all_using_classic_n=sum(i["all_routes_family"] == V[0] for i in q),
        soroban_cheaper_n=sum(Dec(i["soroban_extra_vs_classic_bp"]) < 0 for i in q),
        classic_staged_xlm=med(a, "staged_classic_xlm", 7),
        parity_cap_xlm=med(a, "parity_cap_xlm", 7),
        classic_min_payout_xlm=med(a, "min_payout_xlm", 7),
        classic_bid_only_min_xlm=med(a, "classic_book_min_xlm", 7),
        classic_pool_state_known_n=sum(x["pool_state_known"] for x in a),
        classic_pool_best_gross_n=sum(x["classic_reproduced_by"] == "Pool" for x in a),
        soroban_min_payout_xlm=med(s, "min_payout_xlm", 7),
        all_min_payout_xlm=med(r, "min_payout_xlm", 7),
        classic_be_premium_bp=med(a, "borrower_premium_bp"),
        classic_be_premium_usdc=med(a, "borrower_premium_usdc", 8),
        classic_profit_at_parity_usdc=med(e, "parity_profit_usdc", 8),
        classic_profit_at_5bp_static_usdc=med(e, "profit_if_borrower_pays_5bp_usdc", 8),
        classic_premium_for_5bp_margin_bp=med(e, "premium_for_target_margin_bp"),
        classic_plus5_requoted_profit_usdc=med(z, "net_profit_usdc", 8),
        soroban_plus5_requoted_profit_usdc=med(
            groups(t, "exact_in", d, test="PLUS5", venue=V[1]), "net_profit_usdc", 8
        ),
        all_plus5_requoted_profit_usdc=med(
            groups(t, "exact_in", d, test="PLUS5", venue=V[2]), "net_profit_usdc", 8
        ),
        classic_plus5_positive_n=sum(Dec(i["net_profit_usdc"]) > 0 for i in z),
        fixed_payout_xlm=f[0]["fixed_payout_xlm"],
        fixed_classic_profit_usdc=med(f, "net_profit_usdc", 8),
        fixed_soroban_only_profit_usdc=med(
            groups(t, "exact_in", d, test="FIXED", venue=V[1]), "net_profit_usdc", 8
        ),
        fixed_all_routes_profit_usdc=med(
            groups(t, "exact_in", d, test="FIXED", venue=V[2]), "net_profit_usdc", 8
        ),
        fixed_classic_usdc=med(f, "quoted_usdc", 7),
        fixed_soroban_only_usdc=med(
            groups(t, "exact_in", d, test="FIXED", venue=V[1]), "quoted_usdc", 7
        ),
        fixed_all_routes_usdc=med(groups(t, "exact_in", d, test="FIXED", venue=V[2]), "quoted_usdc", 7),
        funding_usdc=med(a, "funding_usdc", 7),
        additional_rebalance_usdc=med(a, "rebalance_usdc", 7),
        classic_price_improvement_needed_bp=med(inv, "required_price_improvement_bp"),
        classic_spread_cost_usdc=med(inv, "spread_cost_at_target_usdc", 8),
        classic_depth_cost_usdc=med(inv, "depth_cost_at_target_usdc", 8),
        classic_pool_saving_usdc=med(inv, "classic_pool_saving_usdc", 8),
        best_split_or_classic_premium_bp=med(split, "best_premium_bp"),
        split_saves_n=sum(i["borrower_best"] == "Split" for i in split),
    )


def build(names=None):
    from half_leg import load_half
    from routing import routed_row

    files = sorted(RAW.glob("w[0-9][0-9]")) if names is None else [RAW / n for n in names]
    with_routes = any((RAW / "axis" / wd.name).is_dir() for wd in files)
    tables = defaultdict(list)
    for wd in files:
        ctx = Inputs(wd)
        pairs = {}
        for d in SIZES:
            for k in ("OUT", "GROSS", "PLUS5", "FIXED", "HALF"):
                if k == "HALF" and d // 2 in SIZES:
                    continue
                p = Pair(ctx, d, k)
                pairs[d, k] = p
                tables["quotes"].extend(quote_records(p))
                tables["audit"].append(audit_row(p))
                if with_routes:
                    tables["classic_routes"].append(routed_row(p))
        assert len(pairs) == 27 and len(list(wd.glob("*.json.gz"))) == 27
        assert len({(p.mode, p.amount) for p in pairs.values()}) == len(pairs)
        tables["windows"].append(window_row(ctx, list(pairs.values())))
        tables["delay"].extend(delay_test(pairs))
        for d in SIZES:
            ref, be = pairs[d, "OUT"], pairs[d, "GROSS"]
            tables["exact_out"].append(exact_out(ref))
            fstage, gstage = Stage(ref), Stage(be)
            if (RAW / "staging" / ctx.win).is_dir():
                tables["first_leg"].append(load_half(be, gstage))
            tables["staging"] += [stage_row(ref, fstage), stage_row(be, gstage)]
            tables["dealer"].extend(gross_rows(be, gstage))
            tables["inventory"].append(inventory(be, gstage))
            tables["classic_control"].append(classic_control(be, gstage))
            tables["scenarios"].extend(theory(be, gstage, sc) for sc in A["cases"])
            for k in ("PLUS5", "FIXED"):
                obs = pairs[d, k]
                tables["exact_in"].extend(sales(obs, ref, Stage(obs)))
            half = pairs[d // 2, "OUT"] if d // 2 in SIZES else pairs[d, "HALF"]
            # Run the HF and balance tests for the full position on the half-size bracket.
            tables["split"].append(mixed(half, d * S, Stage(half, d * S)))
    tables["summary"] = [summarize(tables, d) for d in SIZES]
    tables["robustness"] = [r for d in SIZES for r in robustness(tables, d)]
    tables.update(axis_tables(tables))
    return tables


def save(tables, output):
    output.mkdir(parents=True, exist_ok=True)
    for k, t in tables.items():
        csv_write(output / (k + ".csv"), t)
    print("Saved", ", ".join(k + " " + str(len(t)) for k, t in tables.items()))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT / "data")
    parser.add_argument("--windows", nargs="+", help="Use e.g. w01 w02, in chronological order")
    args = parser.parse_args()
    save(build(args.windows), args.output)
