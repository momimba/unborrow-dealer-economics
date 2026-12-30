"""Separate full Horizon path competition from paired, direct-market staged economics."""

from decimal import Decimal as D

from market import BPS, A, S, Stage, atom, ceil, costs, dec, delta_bps, fmt


def routed_row(p):
    q, b = p.classic, p.direct
    base = next(x for x in A["cases"] if x["name"] == "base")
    c = costs(p.ctx, p.D, base)
    gas = p.ctx.classic
    row = dict(
        window=p.ctx.win,
        debt_usdc=p.size,
        test=p.kind,
        horizon_utc=q.end,
        ledger=p.ledger,
        mode="strict-receive" if p.mode == "out" else "strict-send",
        best_path=q.route,
        paths_returned=len(p.h["data"]["_embedded"]["records"]),
        best_is_multihop=int(p.indirect),
        best_input_xlm=fmt(q.x),
        best_output_usdc=fmt(q.y),
        direct_input_xlm=fmt(b.x) if b else "",
        direct_output_usdc=fmt(b.y) if b else "",
        input_saved_xlm="",
        output_gained_usdc="",
        best_advantage_bp="",
        direct_source=p.direct_match,
        direct_minus_quote_atoms=p.direct_residual,
        network_xlm=fmt(gas),
        direct_stage_cap_xlm="",
        best_min_payout_xlm="",
        direct_min_payout_xlm="",
        best_premium_vs_direct_stage_bp="",
        direct_premium_vs_direct_stage_bp="",
        conditional_best_fits_direct_cap="",
        conditional_matched_half_xlm="",
        conditional_matched_stage_total_xlm="",
        conditional_best_premium_vs_matched_bp="",
        best_net_sale_usdc="",
        direct_net_sale_usdc="",
        raw_file=p.file,
    )
    if b:
        if p.mode == "out":
            row.update(input_saved_xlm=fmt(b.x - q.x), best_advantage_bp=dec(-delta_bps(q.x, b.x)))
        else:
            row.update(output_gained_usdc=fmt(q.y - b.y), best_advantage_bp=dec(delta_bps(q.y, b.y)))
    if p.kind == "GROSS":
        st = Stage(p)
        cap = st.cap(c.guard)
        assert b and c.gross(p.D) == q.y == b.y
        row.update(
            direct_stage_cap_xlm=fmt(cap),
            best_min_payout_xlm=fmt(q.x + gas),
            direct_min_payout_xlm=fmt(b.x + gas),
            best_premium_vs_direct_stage_bp=dec(st.premium_bp(q.x + gas, c.guard)),
            direct_premium_vs_direct_stage_bp=dec(st.premium_bp(b.x + gas, c.guard)),
            conditional_best_fits_direct_cap=int(q.x + gas <= cap),
        )
        if p.indirect:
            # Scenario only. Apply the observed aggregate rate to a *smaller*
            # total output D once. Make no claim about the two marginal prices.
            half = ceil(q.x * p.D, 2 * q.y)
            burn = st.burn(half)
            first, second = st.init_shares - burn, st.init_shares - 2 * burn
            assert st.available(half, burn) and st.available(2 * half, 2 * burn)
            assert min(st.hf(first, p.D), st.hf(second, p.D // 2)) >= atom(A["min_hf"])
            assert st.effective(second) >= st.minimum
            alt = st.initial - st.val(second) + st.fee
            gap = st.spend(q.x + gas) + c.guard - alt
            row.update(
                conditional_matched_half_xlm=fmt(half),
                conditional_matched_stage_total_xlm=fmt(alt),
                conditional_best_premium_vs_matched_bp=dec(D(gap) * p.book.mid * BPS / p.D),
            )
    elif p.mode == "in":

        def pnl(y):
            return dec((y - p.D - c.expenses - gas * p.book.mid) / S, 8)

        row.update(best_net_sale_usdc=pnl(q.y), direct_net_sale_usdc=pnl(b.y) if b else "")
    return row
