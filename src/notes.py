"""Write the short English report from local tables. The calculation details live in METHOD.md."""

import argparse
from pathlib import Path
from statistics import median

from market import ROOT
from report import Results, f, limits


def write_summary(root):
    m = Results(root / "data")
    lines = []
    add = lines.append
    total = m.nout
    add("# Unborrow dealer economics on Stellar Mainnet")
    add(f"**{m.period}**")
    add(f"We compared XLM sales for six USDC debt sizes across {m.n} market snapshots.")
    add(
        f"**A dealer matching the borrower’s staged cost on direct Classic liquidity would lose money in {m.under}/{total} cases.** "
        f"By size, the median premium for breaking even was {limits(m.hurdles)} basis points (bp) of debt. "
        f"A 5 bp dealer margin required a borrower premium of {limits(m.five)} bp. Atomic settlement clears the loan. The dealer still has to sell the XLM."
    )
    ref = m.sums[1000]
    add("## Who pays and who earns")
    add(
        "**Borrower premium** measures the extra all-in XLM cost relative to staged self-repayment. "
        "It includes share rounding and the borrower’s Guard charge. We value the difference at the Classic midpoint and express it in bp of the debt. "
        "**Dealer profit** measures USDC proceeds from selling the payout after deducting the debt, funding, incremental rebalancing and hedge fees. The dealer receives no Guard fee."
    )
    add(
        f"On a **1,000 USDC** debt a hypothetical 5 bp premium costs the borrower **0.50 USDC** in extra collateral value. "
        f"With unchanged prices the dealer’s median [modeled profit](data/scenarios.csv) is **{f(ref['classic_profit_at_5bp_static_usdc'], 3)} USDC** "
        f"({m.mf('scenarios', 'profit_if_borrower_pays_5bp_bp', 1000, case='base')} bp). "
        f"Matching staged cost gives a median loss of {f(-float(ref['classic_profit_at_parity_usdc']), 3)} USDC."
    )
    add("## Can both sides benefit?")
    # Report the original timing and outcome flags without repricing a sale.
    cases = m.data["delay"]
    matched = [r for r in cases if r["within_15s_of_target"] == "1"]
    joint = sum(int(r["borrower_saves_and_dealer_gains"]) for r in matched)
    savings = sum(
        r["staged_second_leg_pass"] == "1" and float(r["borrower_premium_vs_later_stage_bp"]) < 0
        for r in matched
    )
    profits = sum(float(r["net_at_initial_plus5_usdc"]) > 0 for r in matched)
    add(
        f"**Borrower savings and dealer profit coincided in {joint}/{len(matched)} synchronized scenarios.** "
        f"At a fixed payout with a 5 bp opening premium, the model showed savings over staged repayment in {savings} cases and net dealer profit in {profits}. "
        "The [timing test](data/delay.csv) priced the dealer’s hedge and the borrower’s second sale on the same Classic order book. "
        f"Of {len(cases)} scenarios across the same {m.n} snapshots, {len(cases) - len(matched)} fell outside the [15-second timing tolerance](METHOD.md#a-common-clock-for-two-hypothetical-strategies)."
    )
    add("## Buying a fixed USDC amount")
    add(
        "[Horizon strict-receive](https://developers.stellar.org/docs/data/apis/horizon/api-reference/list-strict-receive-payment-paths) "
        f"required less XLM than [Soroswap Buy](https://app.soroswap.finance/) (EXACT_OUT, Soroban-only) in {m.hwins}/{total} cases. "
        f"Classic stayed cheaper at all three [surrounding reads](data/robustness.csv) in {int(m.above)}/{total} cases. "
        f"Soroswap selected [SDEX](https://docs.soroswap.finance/api/sdex) in {m.repeat}/{total} all-routes quotes. These share Classic liquidity."
    )
    rows = [
        "| Debt (USDC) | Classic XLM | Soroban-only XLM | All-routes XLM | All via SDEX | Classic vs bid (bp) |",
        "|---:|---:|---:|---:|---:|---:|",
    ]
    for d, r in m.sums.items():
        rows.append(
            "| "
            + " | ".join(
                [
                    f"{d:,}",
                    *[f(r[k], 2) for k in ("classic_xlm", "soroban_only_xlm", "all_routes_xlm")],
                    r["all_using_classic_n"] + "/" + str(m.n),
                    f(r["classic_shortfall_bid_bp"], 2),
                ]
            )
            + " |"
        )
    add("\n".join(rows))
    extra = (
        (
            f" With stable Horizon quotes, Soroswap via SDEX cost a median {f(median(m.same_price), 2)} bp more "
            f"XLM in {len(m.same_price)} cases. We count the [fee](https://docs.soroswap.finance/api/fees) once, within the quote."
        )
        if m.same_price
        else ""
    )
    add(
        "[Medians by debt](data/exact_out.csv). Bid shortfall compares the effective rate to the best direct bid. Realized slippage is unknown."
        + extra
    )
    add("![Extra XLM cost relative to Classic](charts/route_cost.png)")
    add("## Dealer payout versus two equal repayments")
    add(
        f"Both sides use the same direct [Classic depth](data/classic_control.csv) without replenishment. We verified pool reserves in {m.lpcount}/{total} cases and used bids alone elsewhere. "
        "This comparison prices debt plus dealer costs on a separate observation, so its XLM amounts can differ from the debt-only table. "
        "The cap preserves the borrower’s staged cost after Guard fees. The minimum covers debt, funding, rebalancing and network fees. "
        "Net amounts freeze that market at parity and at a 5 bp borrower premium."
    )
    rows = [
        "| Debt (USDC) | Staged total XLM | Payout cap XLM | Minimum XLM | Premium (bp) | Net at cap (USDC) | Net at +5 bp (USDC) |",
        "|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for d, r in m.sums.items():
        rows.append(
            "| "
            + " | ".join(
                [
                    f"{d:,}",
                    *[
                        f(r[k], 3)
                        for k in ("classic_staged_xlm", "parity_cap_xlm", "classic_min_payout_xlm")
                    ],
                    f(r["classic_be_premium_bp"], 2),
                    f(r["classic_profit_at_parity_usdc"], 3, True),
                    f(r["classic_profit_at_5bp_static_usdc"], 3, True),
                ]
            )
            + " |"
        )
    add("\n".join(rows))
    adverse = median(m.vals("scenarios", "premium_at_break_even_bp", 1000, case="adverse_10"))
    add(
        f"At 1,000 USDC, median [funding and rebalancing costs](data/inventory.csv) were {f(ref['funding_usdc'], 4)} and "
        f"{f(ref['additional_rebalance_usdc'], 4)} USDC. A 10 bp adverse move raised the [break-even premium](data/scenarios.csv) "
        f"from {f(ref['classic_be_premium_bp'], 2)} to {f(adverse, 2)} bp."
    )
    add(
        f"The [gross-target quotes](data/dealer.csv) met the direct cap in {m.sorobe}/{total} Soroban-only and {m.allbe}/{total} all-routes cases. "
        f"[Indirect Classic paths](data/classic_routes.csv) met it in {m.indirect_fit}/{total}. Borrowers may also access those paths. "
        "Two successive indirect fills remain unverified."
    )
    if "first_leg" in m.data:
        sub = m.data["first_leg"]
        matches = [r for r in sub if r["status"] == "matched"]
        options = sum(bool(r["indirect_option"]) for r in matches)
        improved = sum(float(r["stage_saving_bp"]) > 0 for r in matches)
        detail = (
            f"An independent route was available in {options} and reduced staged cost in {improved}."
            if options
            else "Horizon showed no separate indirect option in this subset."
        )
        add(
            f"The model reproduced {len(matches)}/{len(sub)} [first sales](data/first_leg.csv) on the same ledger within 0.000001 XLM. "
            + detail
        )
    add("## Selling a fixed XLM payout")
    gains = [
        sum(v > 0 for v in m.vals("exact_in", "net_profit_bp", test="PLUS5", venue=name))
        for name in ("Soroban-only", "All-routes")
    ]
    add(
        "[Horizon strict-send](https://developers.stellar.org/docs/data/apis/horizon/api-reference/list-strict-send-payment-paths) "
        "and Soroswap Sell (EXACT_IN) used identical inputs. [FIXED](data/exact_in.csv) holds the opening XLM payout. "
        f"PLUS5 resets each window, targeting a 5 bp premium (median {median(m.lock_premium):.2f} bp, observed range {limits(m.lock_premium)} bp at pricing). "
        f"After a median {median(m.elapsed):.1f} seconds, {m.positive}/{total} best Classic quotes and "
        f"{m.direct_positive}/{total} direct alternatives showed a modeled profit. The corresponding counts were {gains[0]}/{total} for Soroban-only and {gains[1]}/{total} for all-routes. "
        "This interval measures quote collection. Settlement time and realized returns are unknown."
    )
    add("![Classic margins at pricing and at requote](charts/dealer_margin.png)")
    if m.axis:
        a = m.axis
        add("## AXIS as a separate benchmark")
        add(
            f"[AXIS strict-receive](https://axis.markets/docs/developers/api/rest/) began after the first {a.prior} windows. "
            f"In {a.nw} [joint windows](data/axis_windows.csv), {a.nmatch}/{a.n} [comparisons](data/axis_comparison.csv) passed timing checks. "
            f"Maximum matched gap was {a.gap:.2f} s. {a.same} shared the Horizon ledger. " + a.outcomes()
        )
        add(
            f"Median [backed bids](data/axis_depth.csv) totaled {a.xlm:,.2f} XLM or {a.bid:,.2f} USDC. "
            f"Median spread was {a.spread:.2f} bp versus {a.classic:.2f} bp on Classic. " + a.controls()
        )
        if a.control_pairs:
            add(
                f"Consecutive 10 USDC [controls](data/axis_controls.csv) shared the same order IDs in {a.control_overlap}/{a.control_pairs} comparisons. "
                "These may include spares. Repeated quotes cannot establish replenishment."
            )
        add(
            "[AXIS fees](https://axis.markets/docs/learn/fees/) are zero for trading and settlement. "
            "Published network examples of 0.003 XLM for one order or 0.014 for eight exclude transaction size. "
            f"[Full-size routes](data/axis_quotes.csv) were also missing for the {a.ngross} gross targets, {a.nfixed} fixed sales and {a.nplus} PLUS5 sales. Missing payout and profit values stay blank."
        )
        add(
            f"[Curve](https://docs.soroswap.finance/aggregator/supported-amms) was enabled in both Soroswap settings. "
            f"It appeared in {a.curve}/{a.scope_count} displayed routes. We add no separate Curve liquidity."
        )
    add("## Assumptions")
    add(
        f"Six hours of funding at {limits(m.funds)}% APR from the [Blend curve](https://github.com/blend-capital/blend-contracts-v2/blob/c19abee5b9be4f49e0cda9057e87d343e5dcc095/pool/src/pool/interest.rs), "
        "1 bp inventory cost, zero transfer and Unborrow fees. Guard uses a Testnet proxy of 0.0502973 XLM. "
        "Staging models five transactions at initial health 1.50 with a 0.0059646 XLM fee proxy plus two swap charges. "
        "The model uses 0.0000100 XLM per Classic operation, two operations for SDEX via Soroswap and 0.0100200 XLM per Soroban hedge including estimated resources. [Methods and fee inputs](METHOD.md)."
    )
    add("## Limits")
    add(
        "**The 60 comparisons share ten irregular snapshots.** Sizes within each snapshot depend on the same market. A 12.6-hour gap separates snapshots eight and nine. "
        f"The largest timing gap for nominal Classic and Soroswap quotes was {max(m.shift):.2f} seconds. AXIS covers only the last five windows. "
        "Treat all results as descriptive. They cannot establish a future win rate or how much borrowers would pay."
    )
    add(
        "The [Soroswap API](https://docs.soroswap.finance/) requires a key. The public form worked without one, omitted Comet and displayed no ledger time. "
        "Quotes can be stale. Actual funding, overhead and live position health are unknown. **Indicative quotes establish neither execution nor demand.**"
    )
    add(
        "Run `python3 -B verify.py` from the extracted [study folder](README.md) to check the original evidence and reproduce the CSVs offline."
    )
    (root / "REPORT.md").write_text("\n\n".join(lines) + "\n", encoding="utf8")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--root", type=Path, default=ROOT)
    write_summary(p.parse_args().root)
