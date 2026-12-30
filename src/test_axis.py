"""Regression tests for AXIS sizes, route status, currency units and quote timing."""

import unittest
from copy import deepcopy
from decimal import Decimal as D

from axis import book_metrics, parse_quote, quote_row, timing
from market import RAW, S, atom, read

LIVE = RAW / "axis" / "w06"


class AxisReplay(unittest.TestCase):
    def test_control_does_not_count_recurring_order_ids_as_new_capacity(self):
        from axis import axis_tables
        from build import build

        records = axis_tables(build(["w06", "w07"]))["axis_controls"]
        rows = [r for r in records if r["size_usdc"] == "10.0000000"]
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[1]["ids_in_both_lists"], 2)
        self.assertEqual(rows[1]["same_id_set"], 1)
        self.assertEqual(rows[1]["extra_vs_classic_bp"], "")

    def setUp(self):
        self.book = read(LIVE / "50-OUT.json.gz")["axis"]
        self.half = read(LIVE / "50-HALF.json.gz")["axis"]["routed"]
        self.control = read(LIVE / "10000-OUT.json.gz")["axis"]["control"]

    def trio(self, r):
        q = dict(
            start_utc=r["started"],
            end_utc=r["ended"],
            ledger=r["data"]["ledger"],
            raw_file="raw",
            input_xlm="92.1382069",
            output_usdc="10.0000000",
            mid_usdc_per_xlm="0.1100000",
        )
        return [q.copy() for i in range(3)]

    def test_strict_receive_and_alternatives(self):
        q = parse_quote(self.half, 25 * S, True, False)
        self.assertEqual((q["sold_xlm"], q["bought_usdc"]), ("231.2985432", "25.0000000"))
        self.assertEqual((q["paths_returned"], q["hops"]), (2, 1))
        self.assertEqual(q["direct_worst_xlm_per_usdc"], "9.303406977780890496")
        self.assertEqual(parse_quote(self.control, 10 * S, True, True)["sold_xlm"], "92.1382069")

    def test_no_partial_output_or_direction_substitution(self):
        for changed in ("direction", "buyingAsset", "amount", "direct", "maxPrice", "partial"):
            r = deepcopy(self.half)
            if changed == "partial":
                r["data"]["paths"][0]["bought"] = "249999999"
            elif changed in ("direction", "buyingAsset"):
                r["data"][changed] = "wrong"
            else:
                r["url"] += "&" + changed + "=1"
            with self.assertRaises(AssertionError, msg=changed):
                parse_quote(r, 25 * S, True, False)

    def test_error_classes_and_blanks(self):
        r = self.book["direct"]
        for code, status in (
            (200, "unfeasible"),
            (200, "rejected"),
            (409, "http_error"),
            (None, "network_error"),
        ):
            r["http"] = code
            r["data"]["status"] = status
            out = parse_quote(r, 50 * S, True, True)
            self.assertEqual((out["status"], out["sold_xlm"], out["bought_usdc"]), (status, "", ""))
            self.assertEqual(out["price_usdc_per_xlm"], "")

    def test_depth_and_spread_units(self):
        out = book_metrics(self.book["depth"], 50)
        self.assertEqual(out["backed_bid_xlm"], "426.0375168")
        self.assertEqual(out["backed_bid_usdc"], "45.791347557")
        self.assertEqual(out["visible_bid_gap_usdc"], "4.208652443")
        self.assertEqual(out["spread_bp"], "99.999661")
        self.assertLess(D(out["bid_to_target_pct"]), 100)
        self.assertEqual(out["bid_levels"], 5)

    def test_empty_one_sided_crossed_and_outage(self):
        r = self.book["depth"]
        r["data"].update(bestAsk="0.1")
        self.assertEqual(book_metrics(r, 50)["crossed"], 1)
        r["data"].update(asks=[], bestAsk=None)
        self.assertEqual(book_metrics(r, 50)["spread_bp"], "")
        r["data"].update(bids=[], bestBid=None)
        self.assertEqual(D(book_metrics(r, 50)["backed_bid_usdc"]), 0)
        r["http"] = 503
        self.assertEqual(book_metrics(r, 50)["backed_bid_usdc"], "")

    def test_midpoint_and_ledger_filter(self):
        r = self.half
        trio = self.trio(r)
        self.assertEqual(timing(r, trio)["time_matched"], 1)
        trio[0]["ledger"] += 3
        self.assertEqual(timing(r, trio)["time_matched"], 0)
        trio[0]["ledger"] -= 1
        self.assertEqual(timing(r, trio)["time_matched"], 1)
        trio[2]["start_utc"] = trio[2]["end_utc"] = "2026-12-29T14:52:01.001Z"
        self.assertEqual(timing(r, trio)["time_matched"], 0)

    def test_synthetic_success_including_rounding_dust(self):
        r = self.control
        base = dict(gross_target_usdc="10.0000000", parity_cap_xlm="90.0000000")
        p = dict(d=10, window="test", kind="GROSS", amount="10.0000000", mode="out")
        r["url"] = r["url"].replace("&direct=true", "")
        row = quote_row("routed", r, self.trio(r), base, p, "example")
        self.assertEqual(row["min_payout_at_1_order_fee_xlm"], "92.1412069")
        self.assertEqual(row["min_payout_at_8_order_fee_xlm"], "92.1522069")
        p.update(kind="FIXED", amount="92.1382069", mode="in")
        r["url"] = (
            r["url"]
            .replace("strict_receive", "strict_send")
            .replace("100000000", str(atom(p["amount"])))
        )
        r["data"]["direction"] = "strict_send"
        r["data"]["paths"][0]["sold"] = "921382067"
        row = quote_row("routed", r, self.trio(r), base, p, "example")
        self.assertEqual(row["unused_xlm"], "0.0000002")
        self.assertEqual(row["net_at_1_order_fee_usdc"], "-0.00033000")
        self.assertEqual(row["net_at_8_order_fee_usdc"], "-0.00154000")
        self.assertEqual(row["min_payout_at_1_order_fee_xlm"], "")


if __name__ == "__main__":
    unittest.main()
