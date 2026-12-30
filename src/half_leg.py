"""Check the first repayment tranche on the dealer's ledger without reusing the direct book."""

from decimal import Decimal as D

from market import (
    BPS,
    GUARD,
    PRIORITY,
    RAW,
    ROOT,
    A,
    atom,
    dec,
    elapsed,
    fmt,
    path_best,
    read,
)


def usable_intermediate(r):
    # Exclude paths that revisit either endpoint or loop through a single asset.
    # This leaves no direct XLM/USDC pair in the candidate indirect leg.
    codes = [x.get("asset_code", "XLM") for x in r["path"]]
    return bool(codes) and not set(codes).intersection({"USDC", "XLM"}) and len(codes) == len(set(codes))


def compare_leg(p, st, response, file):
    assert p.kind == "GROSS" and st.D == p.D and p.D % 2 == 0
    half = p.D // 2
    gas = p.ctx.classic
    guard = GUARD["median"]
    # The direct control can use one or two operations, updating depth between operations.
    direct = min(p.book.buy(p.amount)[0] + gas, sum(p.book.buy(half, p.amount - half)) + 2 * gas)
    row = dict(
        window=p.ctx.win,
        debt_usdc=p.size,
        gross_utc=p.classic.end,
        ledger=p.ledger,
        first_target_usdc=fmt(half),
        modeled_first_xlm=fmt(st.x1),
        modeled_first_source=st.legs[0][0],
        status="",
        chosen_read="",
        half_ledger="",
        half_utc="",
        half_midpoint_gap_sec="",
        paths_returned="",
        quoted_direct_xlm="",
        model_minus_quote_atoms="",
        within_10_atoms="",
        best_half_path="",
        best_half_xlm="",
        indirect_option="",
        indirect_xlm="",
        alternative_stage_xlm="",
        alternative_feasible="",
        alternative_hedge_xlm="",
        direct_stage_xlm=fmt(st.total),
        direct_cap_xlm=fmt(st.cap(guard)),
        direct_hedge_xlm=fmt(direct),
        best_stage_xlm="",
        best_cap_xlm="",
        best_hedge_xlm="",
        stage_saving_bp="",
        dealer_meets_cap="",
        min_borrower_premium_bp="",
        raw_file=file,
        paired_raw_file=p.file,
    )
    candidates = []
    for tag in PRIORITY:
        q = response[tag]
        if "error" in q:
            continue
        if not q["data"]["_embedded"]["records"]:
            continue
        best, path = path_best(q, "out", half)
        gap = abs(elapsed(q["started"], p.classic.start) + elapsed(q["ended"], p.classic.end)) / 2
        if p.aligned and q["ledger"] == p.ledger and gap <= 5:
            candidates.append((gap, tag, best, path))
    if not candidates:
        row["status"] = (
            "missing_same_ledger" if any(response[k].get("ledger") for k in PRIORITY) else "read_error"
        )
        return row
    gap, tag, best, path = min(candidates, key=lambda item: item[0])
    q = response[tag]
    records = q["data"]["_embedded"]["records"]
    row.update(
        chosen_read=tag,
        half_ledger=q["ledger"],
        half_utc=q["ended"],
        half_midpoint_gap_sec=dec(gap, 4),
        paths_returned=len(records),
        best_half_path=path,
        best_half_xlm=fmt(best),
    )
    exact = [atom(r["source_amount"]) for r in records if not r["path"]]
    if not exact:
        row["status"] = "no_direct_record"
        return row
    (observed,) = exact
    error = st.x1 - observed
    row.update(
        quoted_direct_xlm=fmt(observed),
        model_minus_quote_atoms=error,
        within_10_atoms=int(abs(error) <= 10),
    )
    if abs(error) > 10:
        row["status"] = "outside_tolerance"
        return row
    via = [r for r in records if usable_intermediate(r)]
    row["status"] = "matched"
    stage, hedge = st.total, direct
    if via:
        route = min(via, key=lambda r: atom(r["source_amount"]))
        x = atom(route["source_amount"])
        # Try the cheaper leg first. The direct leg uses fresh depth, disjoint from the other markets.
        x1, x2 = sorted([x, st.x1])
        burn1, burn2 = st.burn(x1), st.burn(x2)
        s1, s2 = st.init_shares - burn1, st.init_shares - burn1 - burn2
        ok = (
            min(st.hf(s1, p.D), st.hf(s2, half)) >= atom(A["min_hf"])
            and st.effective(s2) >= st.minimum
            and st.available(x1, burn1)
            and st.available(x1 + x2, burn1 + burn2)
        )
        alternative = st.initial - st.val(s2) + st.fee
        hedge_option = x + p.book.buy(p.amount - half)[0] + 2 * gas
        row.update(
            indirect_option=" > ".join(["XLM"] + [z["asset_code"] for z in route["path"]] + ["USDC"]),
            indirect_xlm=fmt(x),
            alternative_stage_xlm=fmt(alternative),
            alternative_feasible=int(ok),
            alternative_hedge_xlm=fmt(hedge_option),
        )
        if ok:
            stage = min(stage, alternative)
        hedge = min(hedge, hedge_option)
    cap = st.val(st.init_shares - st.burn(st.initial - stage + guard))
    assert st.spend(cap) + guard <= stage < st.spend(cap + 1) + guard
    assert st.available(hedge, st.burn(hedge))
    row.update(
        best_stage_xlm=fmt(stage),
        best_cap_xlm=fmt(cap),
        best_hedge_xlm=fmt(hedge),
        stage_saving_bp=dec((st.total - stage) * p.book.mid * BPS / p.D),
        dealer_meets_cap=int(hedge <= cap),
        min_borrower_premium_bp=dec(D(st.spend(hedge) + guard - stage) * p.book.mid * BPS / p.D),
    )
    return row


def load_half(p, st):
    file = RAW / "staging" / p.ctx.win / f"{p.size}-GROSS.json.gz"
    data = read(file)
    assert data["plan"] == read(ROOT / p.file)["plan"]
    return compare_leg(p, st, data, file.relative_to(ROOT).as_posix())
