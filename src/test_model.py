"""Small deterministic tests, including exposure to order-dependent venue labels."""

import unittest
from dataclasses import replace
from decimal import Decimal as Dec

from build import classic_control, exact_out, inventory, theory
from market import (
    RAW,
    ROOT,
    A,
    Book,
    ClassicPool,
    Inputs,
    Pair,
    Stage,
    ThinBook,
    V,
    atom,
    costs,
    fmt,
    parse_app,
    read,
)


class Checks(unittest.TestCase):
    def test_saved_first_leg_on_dealer_ledger(self):
        from half_leg import load_half

        p = Pair(Inputs(RAW / "w10"), 10000, "GROSS")
        r = load_half(p, Stage(p))
        self.assertEqual(r["status"], "matched")
        self.assertEqual(r["ledger"], r["half_ledger"])
        self.assertEqual(r["quoted_direct_xlm"], "45680.1214440")
        self.assertEqual(r["model_minus_quote_atoms"], 0)
        self.assertEqual(r["direct_stage_xlm"], r["best_stage_xlm"])

    def test_synthetic_half_control_never_reuses_direct_depth(self):
        from copy import deepcopy

        from half_leg import compare_leg

        p = Pair(Inputs(RAW / "w08"), 50, "GROSS")
        stage = Stage(p)
        q = deepcopy(p.h)
        amount = fmt(p.D // 2)
        q["url"] = q["url"].replace(fmt(p.amount), amount)
        records = q["data"]["_embedded"]["records"]
        for r in records:
            r["destination_amount"] = amount
            r["source_amount"] = fmt(stage.x1 - (1_000_000 if r["path"] else 0))
        demo = {tag: q for tag in ("middle", "before", "after")}

        def result():
            return compare_leg(p, stage, demo, "fixture")

        a = result()
        self.assertEqual(a["status"], "matched")
        self.assertEqual(a["indirect_option"], "XLM > XRP > USDC")
        self.assertLess(Dec(a["best_stage_xlm"]), Dec(a["direct_stage_xlm"]))
        self.assertLess(Dec(a["best_hedge_xlm"]), Dec(a["direct_hedge_xlm"]))
        self.assertEqual(a["dealer_meets_cap"], 0)
        records[0]["path"][0]["asset_code"] = "USDC"
        self.assertEqual(result()["indirect_option"], "")
        self.assertEqual(result()["best_stage_xlm"], a["direct_stage_xlm"])
        q["ledger"] += 1
        self.assertEqual(result()["status"], "missing_same_ledger")
        self.assertEqual(result()["best_cap_xlm"], "")

    def test_best_indirect_quote_and_matched_market_are_separate(self):
        from build import gross_rows
        from routing import routed_row

        ctx = Inputs(RAW / "w08")
        quote = Pair(ctx, 50, "GROSS")
        r = routed_row(quote)
        self.assertEqual(quote.classic.route, "XLM > XRP > USDC")
        self.assertEqual(quote.match, "Multi-hop")
        self.assertEqual(quote.direct_residual, 0)
        self.assertEqual(r["input_saved_xlm"], "0.2343137")
        dealer = next(gross_rows(quote, Stage(quote)))
        self.assertEqual(r["direct_min_payout_xlm"], dealer["min_payout_xlm"])
        self.assertLess(Dec(r["best_premium_vs_direct_stage_bp"]), 0)
        self.assertGreater(Dec(r["conditional_best_premium_vs_matched_bp"]), 0)
        sale = routed_row(Pair(ctx, 50, "PLUS5"))
        self.assertEqual(sale["output_gained_usdc"], "0.0255431")
        self.assertGreater(Dec(sale["best_net_sale_usdc"]), 0)
        self.assertLess(Dec(sale["direct_net_sale_usdc"]), 0)

    def test_partial_level(self):
        # 40 USDC at 0.125 and another 100 at 0.10. A reset would underprice leg two.
        from market import ISSUER

        def level(amount, n, d):
            return dict(amount=amount, price_r=dict(n=n, d=d))

        b = Book(
            dict(
                ledger=1,
                data=dict(
                    base={"asset_type": "native"},
                    counter={"asset_code": "USDC", "asset_issuer": ISSUER},
                    bids=[level("40", 1, 8), level("100", 1, 10)],
                    asks=[level("30", 1, 7)],
                ),
            )
        )
        self.assertEqual(b.buy(atom(30), atom(30)), (atom(240), atom(280)))
        self.assertEqual(b.sell(atom(520)), atom(60))
        self.assertEqual(b.sell(atom(520) - 1), atom(60) - 1)
        with self.assertRaises(ThinBook):
            b.buy(atom(141))
        with self.assertRaises(ThinBook):
            b.sell(atom(1321))

    def test_alternating_order(self):
        c = Inputs(RAW / "w01")
        for d in [50, 100, 500, 1000, 5000, 10000]:
            p = Pair(c, d, "OUT")
            p.quotes = {v: p.quotes[v] for v in V}
            a = exact_out(p)
            p.quotes = {v: p.quotes[v] for v in (V[0], V[2], V[1])}
            b = exact_out(p)
            self.assertEqual(a, b)
            self.assertEqual(a["soroban_only_xlm"], fmt(p.quotes[V[1]].x))
            self.assertEqual(a["all_routes_xlm"], fmt(p.quotes[V[2]].x))

    def test_fee_paid_once(self):
        p = Pair(Inputs(RAW / "w01"), 500, "OUT")
        self.assertEqual(p.classic.x, atom("4515.0719750"))
        self.assertEqual(p.quotes[V[2]].x, atom("4519.5870469"))
        self.assertEqual(p.quotes[V[2]].family, "Classic")
        self.assertEqual(p.quotes[V[1]].family, "Soroban")
        self.assertEqual(p.label(), "Classic via Soroswap")
        self.assertAlmostEqual(float(exact_out(p)["all_extra_vs_classic_bp"]), 10, places=4)

    def test_debt_and_hedge(self):
        c = Inputs(RAW / "w01")
        p = Pair(c, 10000, "GROSS")
        st = Stage(p)
        cost = costs(c, p.D, A["cases"][0])
        self.assertEqual(fmt(cost.gross(p.D)), "10001.5166610")
        self.assertTrue(st.single_blocked and st.feasible)
        x = theory(p, st, A["cases"][0])
        self.assertLess(Dec(x["parity_profit_usdc"]), 0)
        self.assertGreater(Dec(x["profit_if_borrower_pays_5bp_usdc"]), 0)
        self.assertEqual(atom(x["min_payout_xlm"]), p.classic.x + c.classic)
        self.assertEqual(st.cap(cost.guard), atom(x["max_payout_at_parity_xlm"]))

    def test_exact_direction_and_scope(self):
        q = read(RAW / "w01" / "50-PLUS5.json.gz")["first"]
        self.assertEqual(q["venue"], "soroban-only")
        self.assertEqual(parse_app(q, "in", atom(q["io"][0])).y, atom("49.9966806"))
        with self.assertRaises(AssertionError):
            parse_app(q, "out", atom(q["io"][1]))
        with self.assertRaises(AssertionError):
            parse_app({**q, "protocols": q["protocols"] + ["SDEX"]}, "in", atom(q["io"][0]))
        with self.assertRaises(AssertionError):
            parse_app(q, "in", atom(q["io"][0]) + 1)

    def test_identical_allocations_permuted(self):
        p = Pair(Inputs(RAW / "w01"), 5000, "OUT")
        v = p.quotes[V[1]]
        self.assertEqual(len(v.legs), 2)
        p.quotes[V[2]] = replace(v, venue=V[2], route=" | ".join(reversed(v.legs)))
        self.assertEqual(p.label(), "Same Soroban split")

    def test_inventory_cost(self):
        p = Pair(Inputs(RAW / "w01"), 10000, "GROSS")
        inv = inventory(p, Stage(p))
        self.assertEqual(inv["first_mid_share_to_cover_pct"], "3.2")
        self.assertLess(Dec(inv["net_at_cap_usdc"]), 0)
        self.assertGreater(Dec(inv["net_at_cap_if_all_at_mid_usdc"]), 0)
        self.assertEqual(
            Dec(inv["net_at_cap_usdc"]), Dec(inv["classic_sale_at_cap_usdc"]) - Dec(inv["target_usdc"])
        )
        self.assertLessEqual(Dec(inv["cost_with_matched_flow_xlm"]), Dec(inv["parity_payout_xlm"]))

    def test_pool_explains_both_directions(self):
        context = Inputs(RAW / "w04")
        for test in ("OUT", "GROSS", "FIXED", "PLUS5"):
            p = Pair(context, 100, test)
            self.assertEqual(p.match, "Pool")
            self.assertEqual(p.residual, 0)
            self.assertGreater(abs(p.bid_residual), 10)
        p = Pair(context, 100, "GROSS")
        s = Stage(p)
        self.assertEqual([k for k, _ in s.legs], ["Bids", "Pool"])
        row = classic_control(p, s)
        self.assertEqual(row["routed_cap_xlm"], "917.2098124")
        self.assertLess(Dec(row["routed_profit_at_cap_usdc"]), 0)
        self.assertEqual(row["mixed_basis_can_mislead"], 1)

    def test_pool_is_not_refilled_or_backdated(self):
        p = Pair(Inputs(RAW / "w04"), 100, "GROSS")
        lp = p.book.lp
        self.assertIsInstance(lp, ClassicPool)
        target = atom("500")
        x = lp.input_for(target)
        self.assertGreaterEqual(lp.output_for(x), target)
        self.assertLess(lp.output_for(x - 1), target)
        self.assertGreater(lp.filled(x, target).input_for(target), x)
        b = read(ROOT / p.file)[p.bookref]["book"]
        for ledger in [lp.last_change - 1, lp.observed + 1]:
            self.assertIsNone(Book({**b, "ledger": ledger}, [lp]).lp)


if __name__ == "__main__":
    unittest.main()
