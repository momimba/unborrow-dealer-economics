"""Compute descriptive statistics for the AXIS supplement from the shipped evidence tables."""

from datetime import datetime
from statistics import median


class AxisResults:
    def __init__(self, m):
        self.by_size = m.data["axis_summary"]
        self.all = [r for r in m.data["axis_comparison"] if r["sampled"] == "1"]
        self.joint = [r for r in self.all if r["all_time_matched"] == "1"]
        self.n = len(self.all)
        self.nw = len({r["window"] for r in self.all})
        self.nmatch = len(self.joint)
        self.prior = len({r["window"] for r in m.data["axis_comparison"] if r["sampled"] == "0"})
        self.same = sum(r["same_ledger_as_horizon"] == "1" for r in self.joint)
        self.gap = max(float(r["max_gap_sec"]) for r in self.joint)
        self.ledger_gap = max(int(r["max_ledger_difference"]) for r in self.joint)
        self.routed = sum(r["routed_status"] == "success" for r in self.joint)
        self.direct = sum(r["direct_status"] == "success" for r in self.joint)
        self.both = sum(r["direct_status"] == r["routed_status"] == "unfeasible" for r in self.joint)
        self.issues = sum(
            r[k + "_status"] not in ("success", "unfeasible")
            for r in self.all
            for k in ("direct", "routed")
        )
        self.book_keys = {(r["window"], r["debt_usdc"]) for r in self.joint}
        self.books = [r for r in m.data["axis_depth"] if (r["window"], r["debt_usdc"]) in self.book_keys]
        times = [datetime.fromisoformat(r["routed_end_utc"].replace("Z", "+00:00")) for r in self.all]
        self.period = f"{min(times):%d %b %H:%M} to {max(times):%d %b %H:%M} UTC"
        self.small = [r for r in self.joint if r["debt_usdc"] == "50"]
        self.cover = median(float(r["bid_to_target_pct"]) for r in self.small)
        self.gap50 = median(float(r["visible_bid_gap_usdc"]) for r in self.small)
        self.bid = median(self.values("backed_bid_usdc"))
        self.xlm = median(self.values("backed_bid_xlm"))
        self.spread = median(self.values("spread_bp"))
        self.classic = median(self.values("classic_spread_bp"))
        q = m.data["axis_quotes"]

        def success(*tests, size=None):
            rows = [r for r in q if r["test"] in tests and (size is None or r["debt_usdc"] == size)]
            return [r for r in rows if r["status"] == "success"], len(rows)

        controls, self.ncontrol = success("CONTROL")
        halves, self.nhalf = success("HALF", size="50")
        self.cok = len(controls)
        comparison = [
            r["same_id_set"]
            for r in m.data["axis_controls"]
            if r["size_usdc"] == "10.0000000" and r["same_id_set"]
        ]
        self.control_overlap = comparison.count("1")
        self.control_pairs = len(comparison)
        self.hok = len(halves)
        self.half_cost = [
            float(r["extra_vs_classic_exact_out_bp"])
            for r in halves
            if r["extra_vs_classic_exact_out_bp"]
        ]
        gross, self.ngross = success("GROSS")
        fixed, self.nfixed = success("FIXED")
        plus, self.nplus = success("PLUS5")
        self.gok, self.fok, self.pok = map(len, (gross, fixed, plus))
        ui = [r for r in m.data["quotes"] if r["venue"] != "Classic"]
        self.curve = sum("CURVE" in r["platform"].split("+") for r in ui)
        self.scope_count = len(ui)

    def values(self, key):
        group = self.joint if key == "classic_spread_bp" else self.books
        return [float(r[key]) for r in group if r[key] != ""]

    def controls(self):
        cost = (
            f" At 25 USDC the median XLM cost difference versus Classic was {median(self.half_cost):+.1f} bp."
            if self.half_cost
            else ""
        )
        return (
            f"AXIS quoted {self.cok}/{self.ncontrol} direct requests for 10 USDC and "
            f"{self.hok}/{self.nhalf} routed requests for 25 USDC.{cost} "
            "These smaller requests do not establish full-size capacity."
        )

    def outcomes(self):
        if self.both == self.nmatch:
            return (
                f"Both AXIS modes returned “unfeasible” for all {self.nmatch} matched repayments. "
                f"At 50 USDC, backed bids covered a median {self.cover:.1f}% of the target, "
                f"leaving a {self.gap50:.2f} USDC gap."
            )
        return (
            f"AXIS returned a full routed quote in {self.routed}/{self.nmatch} matched tests and a direct quote in "
            f"{self.direct}/{self.nmatch}. Both returned “unfeasible” in {self.both} cases. "
            f"Backed bids covered a median {self.cover:.1f}% of the 50 USDC target."
        )

    def extra(self):
        return (
            f"AXIS also quoted {self.gok}/{self.ngross} gross repayment requests, {self.fok}/{self.nfixed} fixed XLM sales "
            f"and {self.pok}/{self.nplus} sales at the 5 bp target. Payout and margin stay blank for unavailable routes."
        )
