"""Render the English research note and its two charts from saved CSVs."""

from __future__ import annotations

import argparse
import csv
from datetime import datetime
from pathlib import Path
from statistics import median

from reportlab.lib.colors import HexColor
from reportlab.pdfgen import canvas

from axis_results import AxisResults
from figures import (
    BG,
    BLUE,
    GRID,
    MINT,
    MUTED,
    PANEL,
    WHITE,
    W,
    chart,
    export_figures,
    line,
    logo,
    mark,
    register_fonts,
    rule,
    txt,
)
from market import CYCLE, GUARD, ROOT, SIZES, V, fmt

PW, PH = 612, 792
M = (PW - W) / 2
SORO = "https://docs.soroswap.finance"
STELLAR = "https://developers.stellar.org/docs/data/apis/horizon/api-reference"
LINKS = {
    "Quote access": SORO + "/api-reference/quote/quote",
    "Guard fees": "https://github.com/momimba/unborrow/blob/2d80c667ca987d04a680eda055b18244e30f4e4e/docs/evidence/rfq-v21.json",
    "AXIS REST": "https://axis.markets/docs/developers/api/rest/",
    "AXIS Mainnet": "https://axis.markets/docs/developers/networks/",
    "AXIS costs": "https://axis.markets/docs/learn/fees/",
    "Soroswap venues": SORO + "/aggregator/supported-amms",
    "Horizon receive": STELLAR + "/list-strict-receive-payment-paths",
    "Horizon send": STELLAR + "/list-strict-send-payment-paths",
    "Swap form": "https://app.soroswap.finance/",
    "SDEX routing": SORO + "/api/sdex",
    "Swap fees": SORO + "/api/fees",
    "Rate curve": "https://github.com/blend-capital/blend-contracts-v2/blob/c19abee5b9be4f49e0cda9057e87d343e5dcc095/pool/src/pool/interest.rs",
    "Network fees": "https://developers.stellar.org/docs/learn/fundamentals/fees-resource-limits-metering",
    "Fee statistics": "https://developers.stellar.org/docs/data/apis/rpc/api-reference/methods/getFeeStats",
    "Order book": STELLAR + "/aggregations/order-books/object",
    "Classic pools": STELLAR + "/list-liquidity-pools",
    "Blend health": "https://docs.blend.capital/users/lending-borrowing/borrowing",
}


def f(x, n=1, sign=False):
    return format(float(x), ("+" if sign else "") + ",." + str(n) + "f")


def limits(v, n=2):
    a, b = f(min(v), n), f(max(v), n)
    return a if a == b else a + " to " + b


class Results:
    def __init__(self, src):
        self.data = {}
        for file in sorted(src.glob("*.csv")):
            with file.open(encoding="utf8") as fp:
                self.data[file.stem] = list(csv.DictReader(fp))
        w = self.data["windows"]
        self.n = len(w)
        self.sizes = SIZES
        self.nout = len(self.data["exact_out"])
        self.first, self.last = w[0]["start_utc"], w[-1]["end_utc"]
        a, b = [datetime.fromisoformat(x.replace("Z", "+00:00")) for x in (self.first, self.last)]
        self.short_date = (f"{a.day}-{b.day} " if a.date() != b.date() else f"{a.day} ") + b.strftime(
            "%b %Y"
        )
        self.period = f"{a:%d %b %H:%M} to {b:%d %b %H:%M} UTC, {b.year}"
        self.sums = {int(x["debt_usdc"]): x for x in self.data["summary"]}
        self.hwins = sum(v > 0 for v in self.vals("exact_out", "soroban_extra_vs_classic_bp"))
        self.above = sum(self.vals("exact_out", "soroban_costlier_all_3"))
        self.below = sum(self.vals("exact_out", "soroban_cheaper_all_3"))
        self.repeat = sum(r["all_routes_family"] == V[0] for r in self.data["exact_out"])
        self.stable = int(sum(self.vals("exact_out", "stable_horizon")))
        self.plus = self.vals("exact_in", "net_profit_bp", test="PLUS5", venue=V[0])
        self.positive = sum(v > 0 for v in self.plus)
        self.elapsed = self.vals("exact_in", "time_from_anchor_sec", test="PLUS5", venue=V[0])
        self.lock_premium = self.vals(
            "exact_in", "premium_at_lock_vs_stage_bp", test="PLUS5", venue=V[0]
        )
        self.cap = self.vals("scenarios", "parity_profit_usdc", case="base")
        self.under = sum(x < 0 for x in self.cap)
        self.mix_saved = sum(r["borrower_best"] == "Split" for r in self.data["split"])
        self.hurdles = [float(x["classic_be_premium_bp"]) for x in self.data["summary"]]
        self.five = [float(x["classic_premium_for_5bp_margin_bp"]) for x in self.data["summary"]]
        self.funds = self.vals("windows", "borrow_apr_pct")
        self.sorobe = sum(r["parity_possible"] == "1" for r in self.data["dealer"] if r["venue"] == V[1])
        self.sororobust = sum(
            r["parity_on_all_3_books"] == "1" for r in self.data["dealer"] if r["venue"] == V[1]
        )
        self.allbe = sum(r["parity_possible"] == "1" for r in self.data["dealer"] if r["venue"] == V[2])
        self.shift = self.vals("exact_out", "max_pair_gap_sec")
        self.same_price = self.vals(
            "exact_out", "all_extra_vs_classic_bp", stable_horizon="1", all_routes_family=V[0]
        )
        self.spaced = [r for r in self.data["robustness"] if r["sample"] == "spaced"]
        cc = self.data["classic_control"]
        self.lpcount = sum(r["pool_state_known"] == "1" for r in cc)
        self.lpmix = sum("Pool" in (r["first_source"], r["second_source"]) for r in cc)
        self.twowins = sum(r["best_one_or_two_meets_cap"] == "1" for r in cc)
        self.mixedbasis = sum(r["mixed_basis_can_mislead"] == "1" for r in cc)
        self.axis = AxisResults(self) if "axis_summary" in self.data else None
        routes = self.data.get("classic_routes", [])
        self.multis = [r for r in routes if r["best_is_multihop"] == "1"]
        self.indirect_nominal = sum(r["test"] == "OUT" for r in self.multis)
        self.indirect_gross = sum(r["test"] == "GROSS" for r in self.multis)
        self.indirect_fit = sum(r["conditional_best_fits_direct_cap"] == "1" for r in self.multis)
        self.direct_positive = sum(
            float(r["direct_net_sale_usdc"]) > 0
            for r in routes
            if r["test"] == "PLUS5" and r["direct_net_sale_usdc"]
        )

    def vals(self, name, col, d=None, **sel):
        return [
            float(r[col])
            for r in self.data[name]
            if r[col] != ""
            and (d is None or int(r["debt_usdc"]) == d)
            and all(r[k] == v for k, v in sel.items())
        ]

    def mf(self, name, col, d=None, n=2, sign=False, **sel):
        return f(median(self.vals(name, col, d, **sel)), n, sign)


def body(c, y, lines, *, x=0, size=14, leading=18.6, width=W, color=MUTED, strong=False):
    for i, s in enumerate(lines):
        txt(c, x, y + i * leading, s, size, "Display" if strong else "Body", color, maxwidth=width)


def text_link(c, label, target, x, y, align="right", size=11.15):
    width = txt(c, x - 12 if align == "right" else x, y, label.upper(), size, "Mono", BLUE, align)
    tip = x - 2 if align == "right" else x + width + 10
    for a, b in ((-6, 6), (-6, 0), (0, 6)):
        line(c, tip + a, y - 7.5 + b, tip, y - 7.5, BLUE, 1.12)
    c.linkURL(LINKS[target], (tip - width - 11, -y - 3, tip + 2, -y + size + 2), relative=1, thickness=0)
    return width + 12


def section(c, y, num, name, link=None):
    a = txt(c, 0, y, f"{num:02d}    {name.upper()}", 11.4, "Mono", BLUE)
    if link:
        b = text_link(c, *link, W, y)
        assert a + b + 10 < W, name
    rule(c, y + 14)


def frame(c, m, page, label, bookmark, headline=None, intro=()):
    c.setFillColor(HexColor(BG))
    c.rect(0, 0, PW, PH, stroke=0, fill=1)
    c.translate(M, PH)
    c.bookmarkPage(f"p{page}")
    c.addOutlineEntry(bookmark, f"p{page}")
    logo(c, 0, 35)
    if page == 1:
        txt(c, 29, 49, "STELLAR MAINNET", 10.7, "Mono", BLUE)
    else:
        txt(c, 26, 50, "Unborrow", 18, "Display", tracking=-0.35, weight=0.36)
    txt(c, W, 49, label, 10.6, "Mono", BLUE, "right")
    rule(c, 69, weight=1.12)
    if headline:
        txt(c, -1, 125, headline, 37.5, "Display", maxwidth=W + 2, tracking=-0.80, weight=0.66)
        body(c, 156, intro)
    rule(c, 728, weight=1.12)
    txt(c, 0, 755, "DEALER RESEARCH", 9.6, "Mono", BLUE)
    txt(c, W / 2, 755, m.short_date.upper(), 9.6, "Mono", MUTED, "center")
    txt(c, W, 755, f"{page:02d} / 06", 9.6, "Mono", BLUE, "right")


def callout(c, top, lines, *, height=61, accent=BLUE, style="note", size=13.6, strong=True):
    c.setLineWidth(1)
    c.setStrokeColor(HexColor(GRID))
    c.setFillColor(HexColor(PANEL))
    c.roundRect(0, -top - height, W, height, 11, fill=1, stroke=1)
    icons = {
        "note": (
            "1111100",
            "1000110",
            "1000011",
            "1000001",
            "1011101",
            "1000001",
            "1011001",
            "1000001",
            "1111111",
        ),
        "swap": (
            "0000100",
            "0000010",
            "1111111",
            "0000010",
            "0100100",
            "0100000",
            "1111111",
            "0100000",
            "0010000",
        ),
        "depth": (
            "0000000",
            "0000001",
            "0000101",
            "0010101",
            "0010101",
            "1010101",
            "1010101",
            "0000000",
            "1111111",
        ),
    }
    for j, row in enumerate(icons[style]):
        for i, k in enumerate(row):
            if k == "1":
                mark(c, 19 + i * 2.9, top + height / 2 + (j - 4) * 2.9, accent, "square", 1.08)
    leading = size * 1.27
    body(
        c,
        top + height / 2 + size * 0.33 - (len(lines) - 1) * leading / 2,
        lines,
        x=55,
        size=size,
        leading=leading,
        width=W - 70,
        color=WHITE,
        strong=strong,
    )


def table(c, y, edges, heads, rows, *, colors=None, step=25, size=14.1, hs=10.4):
    # First column left aligned. Validate neighbouring text runs including negative signs.
    def row(yy, fields, head=False):
        end = -100
        for i, (x, s) in enumerate(zip(edges, fields, strict=True)):
            col = BLUE if head else (colors or {}).get(i, WHITE)
            face = "Mono" if head else ("Display" if i == 0 or col != WHITE else "Body")
            width = txt(c, x, yy, s, hs if head else size, face, col, "right" if i else "left")
            assert (x - width if i else x) >= end + 7, (s, end, x - width)
            end = x if i else x + width

    row(y, heads, True)
    rule(c, y + 10, weight=0.8)
    for i, fields in enumerate(rows):
        yy = y + step + 2 + i * step
        row(yy, fields)
        if i < len(rows) - 1:
            rule(c, yy + step / 2 - 4, weight=0.8)


def insert_chart(c, m, top, number):
    c.saveState()
    c.translate(0, -top)
    chart(c, m, number)
    c.restoreState()


def cover(c, m):
    frame(c, m, 1, "XLM  /  USDC", "Unborrow dealer economics")
    txt(c, -3, 172, "Unborrow", 71, "Display", BLUE, tracking=-1.98, weight=1.48)
    txt(c, -3, 242, "Dealer Economics", 66, "Display", maxwidth=W + 4, tracking=-1.76, weight=1.32)
    txt(c, 0, 290, "XLM collateral and USDC repayment", 27, "Display", maxwidth=W)
    rule(c, 338, weight=1.15)
    body(
        c,
        397,
        [
            "Can a dealer match the cost of staged repayment",
            "and still earn a profit by selling the XLM payout?",
        ],
        size=21.5,
        leading=28,
        color=WHITE,
    )
    rule(c, 491, weight=1.15)
    txt(c, -3, 602, f"{m.under}/{m.nout}", 72, "Display", BLUE, maxwidth=209, tracking=-2.2, weight=1.45)
    txt(c, 0, 637, "Modeled dealer losses", 18.1, "Display", maxwidth=216)
    txt(c, 0, 661, "At the staged cost on Classic", 14.5, "Body", MUTED, maxwidth=216)
    line(c, 220, 532, 220, 670, GRID, 1, True)
    for i, (n, title, caption) in enumerate(
        [
            (m.n, f"{m.n} market snapshots", "Six debt sizes per snapshot"),
            (m.axis.nw, f"{m.axis.nw} with AXIS", "Indicative quotes only"),
        ]
    ):
        y = 564 + i * 75
        for j in range(m.n):
            mark(
                c,
                249 + j % 5 * 9,
                y - 8 + (j // 5) * 9,
                (BLUE if i == 0 else MINT) if j >= m.n - n else GRID,
                size=3,
            )
        txt(c, 308, y, title, 18, "Display", maxwidth=W - 308)
        txt(c, 308, y + 23, caption, 14.4, "Body", MUTED, maxwidth=W - 308)
    c.showPage()


def out_page(c, m):
    frame(
        c,
        m,
        2,
        "QUOTES  /  EXACT_OUT",
        "Buying a fixed USDC amount",
        "Buying a fixed USDC amount",
        [
            f"Classic required less XLM than Soroban-only in {m.hwins} of {m.nout} comparisons. Soroswap",
            f"used SDEX in {m.repeat} all-routes quotes, so those quotes reuse Classic liquidity.",
        ],
    )
    section(c, 207, 1, "Median XLM for each debt", ("Horizon strict-receive", "Horizon receive"))
    rows = []
    for d, r in m.sums.items():
        rows.append(
            [
                f"{d:,}",
                *[
                    f(r[k], 2)
                    for k in (
                        "classic_xlm",
                        "soroban_only_xlm",
                        "all_routes_xlm",
                        "classic_shortfall_bid_bp",
                    )
                ],
            ]
        )
    table(
        c,
        244,
        [0, 157, 285, 404, W],
        ["USDC", "CLASSIC", "SOROBAN-ONLY", "ALL-ROUTES", "BID GAP BP"],
        rows,
        colors={1: BLUE},
        step=23.8,
        size=14.35,
    )
    body(
        c,
        410,
        [
            "The gap measures Classic’s quoted rate shortfall from the best direct bid.",
            "One basis point (bp) is 0.01%. Realized slippage is unknown.",
        ],
        size=13.4,
        leading=17.4,
    )
    section(c, 460, 2, "Soroswap cost by route", ("Soroswap Buy", "Swap form"))
    insert_chart(c, m, 484, 1)
    body(
        c,
        693,
        [
            f"Across {len(m.same_price)} SDEX quotes with stable Horizon prices, Soroswap required a median",
            f"{f(median(m.same_price), 2)} bp more XLM. We count the fee embedded in each quote only once.",
        ],
        size=13.2,
        leading=17,
    )
    c.showPage()


def economics(c, m):
    r = m.sums[1000]
    net = m.mf("scenarios", "profit_if_borrower_pays_5bp_bp", 1000, case="base")
    frame(
        c,
        m,
        3,
        "CLASSIC  /  STAGED REPAYMENT",
        "Borrower premium and dealer profit",
        "Premium and dealer profit",
        [
            "We priced both strategies on a separate, shared snapshot of direct Classic",
            "liquidity. The borrower sells XLM in two steps. The dealer sells after repayment.",
        ],
    )
    section(c, 207, 1, "1,000 USDC debt at a 5 bp premium", ("Guard fee", "Guard fees"))
    line(c, 254, 241, 254, 360, GRID, 0.96, True)
    txt(c, -1, 277, "0.50 USDC", 42, "Display", BLUE, maxwidth=241, tracking=-0.92)
    txt(
        c,
        277,
        277,
        f"{f(r['classic_profit_at_5bp_static_usdc'], 3, True)} USDC",
        42,
        "Display",
        MINT,
        maxwidth=240,
        tracking=-0.92,
    )
    txt(c, 0, 305, "Borrower premium", 18.6, "Display")
    txt(c, 278, 305, f"Median dealer profit, {net} bp", 18.6, "Display", maxwidth=238)
    body(
        c,
        329,
        [
            "Extra collateral cost over staging,",
            "including Guard and share rounding,",
            "valued at the Classic midpoint.",
        ],
        size=13.45,
        leading=16.8,
        width=247,
    )
    body(
        c,
        329,
        [
            "Sale proceeds less debt, funding,",
            "rebalancing and hedge fees. The",
            "borrower pays Guard separately.",
        ],
        x=278,
        width=238,
        size=13.45,
        leading=16.8,
    )
    section(c, 396, 2, "Median payouts and break-even premiums")
    rows = []
    for d, s in m.sums.items():
        rows.append(
            [
                f"{d:,}",
                *[
                    f(s[k], 3)
                    for k in ("classic_staged_xlm", "parity_cap_xlm", "classic_min_payout_xlm")
                ],
                f(s["classic_be_premium_bp"], 2),
                f(s["classic_profit_at_5bp_static_usdc"], 3, True),
            ]
        )
    table(
        c,
        433,
        [0, 148, 239, 335, 419, W],
        ["USDC", "STAGE XLM", "CAP XLM", "MIN XLM", "BE BP", "NET USDC"],
        rows,
        colors={4: BLUE, 5: MINT},
        step=23.8,
        size=13.65,
        hs=10.05,
    )
    body(
        c,
        600,
        [
            "The cap matches the borrower’s staged cost. The minimum covers dealer costs.",
            "BE gives the premium at that minimum. Net assumes a 5 bp borrower premium",
            f"and unchanged prices. At the cap, the median loss on 1,000 USDC was {f(-float(r['classic_profit_at_parity_usdc']), 3)} USDC.",
        ],
        size=13.3,
        leading=17,
    )
    callout(
        c,
        654,
        [
            f"By loan size, median break-even premiums ranged from {limits(m.hurdles)} bp.",
            f"To earn 5 bp after costs, the dealer needed a premium of {limits(m.five)} bp.",
        ],
        height=56,
        accent=MINT,
        style="note",
        size=13.55,
    )
    c.showPage()


def in_page(c, m):
    frame(
        c,
        m,
        4,
        "PAYOUT  /  EXACT_IN",
        "Selling a fixed XLM payout",
        "Selling a fixed XLM payout",
        [
            "Horizon strict-send and Soroswap Sell take the same XLM amount. Holding the",
            "opening payout across all ten snapshots shows what a stale quote could cost.",
        ],
    )
    section(c, 207, 1, "Fixed payout and median USDC received", ("Strict-send", "Horizon send"))
    rows = []
    for d, r in m.sums.items():
        rows.append(
            [
                f"{d:,}",
                f(r["fixed_payout_xlm"], 3),
                *[
                    f(r[k], 2)
                    for k in ("fixed_classic_usdc", "fixed_soroban_only_usdc", "fixed_all_routes_usdc")
                ],
            ]
        )
    table(
        c,
        244,
        [0, 159, 270, 397, W],
        ["DEBT USDC", "PAYOUT XLM", "CLASSIC", "SOROBAN-ONLY", "ALL-ROUTES"],
        rows,
        colors={1: BLUE},
        step=23,
        size=14.1,
    )
    section(c, 411, 2, "New payout each snapshot", ("Soroswap Sell", "Swap form"))
    body(
        c,
        447,
        [
            f"PLUS5 targets a 5 bp premium. At pricing it ranged from {limits(m.lock_premium)} bp",
            f"with a median of {f(median(m.lock_premium), 2)} bp. We held that payout fixed for the next quote.",
        ],
        size=13.5,
        leading=17.6,
    )
    insert_chart(c, m, 475, 2)
    soroban, all_routes = [
        sum(p > 0 for p in m.vals("exact_in", "net_profit_bp", test="PLUS5", venue=v)) for v in V[1:]
    ]
    body(
        c,
        677,
        [
            f"After a median {median(m.elapsed):.1f} seconds, {m.positive}/{m.nout} best Classic quotes and {m.direct_positive}/{m.nout} direct quotes gave",
            f"a modeled gain. Soroban-only had {soroban}/{m.nout} gains and all-routes had {all_routes}/{m.nout}. The delay",
            "measures quote collection. Settlement time and realized returns are unknown.",
        ],
        size=13.15,
        leading=16.6,
    )
    c.showPage()


def axis_page(c, m):
    a = m.axis
    frame(
        c,
        m,
        5,
        "AXIS  /  STELLAR MAINNET",
        "AXIS order book and availability",
        "AXIS fell short of 50 USDC",
        [
            f"AXIS joined the last {a.nw} snapshots. Direct and routed strict-receive requests both",
            f"returned “unfeasible” for all {a.nmatch} matched cases, across all six debt sizes.",
        ],
    )
    section(c, 207, 1, "Backed bids and spread", ("AXIS REST", "AXIS REST"))
    line(c, 252, 242, 252, 335, GRID, 0.95, True)
    txt(c, -1, 276, f"{a.bid:.2f} USDC", 39.5, "Display", BLUE)
    txt(c, 0, 304, "Median backed bids", 17.6, "Display")
    txt(c, 0, 327, f"{a.xlm:.2f} XLM across bid levels", 14.1, "Body", MUTED)
    txt(c, 276, 276, f"{a.spread:.2f} bp", 39.5, "Display", BLUE)
    txt(c, 277, 304, "Median AXIS spread", 17.6, "Display")
    txt(c, 277, 327, f"{a.classic:.2f} bp on matched Classic books", 14.1, "Body", MUTED, maxwidth=239)
    callout(
        c,
        354,
        [
            f"Backed bids covered {a.cover:.1f}% of the 50 USDC target at the median.",
            f"The {a.gap50:.2f} USDC gap left no full quote. Dealer profit is unknown.",
        ],
        height=60,
        style="depth",
    )
    section(c, 450, 2, "Smaller control requests", ("AXIS fees", "AXIS costs"))
    table(
        c,
        490,
        [0, 256, 364, W],
        ["TARGET", "MODE", "QUOTED", "VS CLASSIC"],
        [
            ["10 USDC", "Direct", f"{a.cok}/{a.ncontrol}", "Unpaired"],
            ["25 USDC", "Routed", f"{a.hok}/{a.nhalf}", f"{median(a.half_cost):+.1f} bp in XLM"],
        ],
        colors={2: MINT},
        step=27.8,
        size=15,
    )
    body(
        c,
        578,
        [
            f"All {a.control_pairs} consecutive 10 USDC comparisons reused the same order IDs, possibly",
            "including spares. A second 25 USDC sale could face depleted liquidity.",
            f"Full-size fixed payouts also had no route in {a.nfixed} tests. Blank fields mean unavailable.",
        ],
        size=13.45,
        leading=17.5,
    )
    rule(c, 636)
    body(
        c,
        661,
        [
            "AXIS charges zero trading and settlement fees. Published network estimates",
            "of 0.003 XLM for one order and 0.014 XLM for eight exclude size charges.",
            f"The largest time gap was {a.gap:.2f} s. In {a.same}/{a.nmatch} cases AXIS and Horizon shared a ledger.",
        ],
        size=13.4,
        leading=17.5,
    )
    c.showPage()


def limits_page(c, m):
    r = m.sums[1000]
    a = m.axis
    adverse = m.mf("scenarios", "premium_at_break_even_bp", 1000, case="adverse_10")
    frame(
        c,
        m,
        6,
        "ASSUMPTIONS  /  EVIDENCE",
        "Assumptions and sample limits",
        "What the sample can show",
        [
            "Ten irregular snapshots span 29 Dec 08:50 to 30 Dec 09:31 UTC, including a",
            "12.6-hour gap. The six sizes share market conditions within each snapshot.",
        ],
    )
    section(c, 207, 1, "Same market for both strategies", ("Blend health", "Blend health"))
    body(
        c,
        249,
        [
            "The staged borrower starts at a health factor of 1.50 and makes two equal",
            "repayments in five transactions. Each sale consumes depth. We verified pool",
            f"reserves in {m.lpcount}/{m.nout} cases and used bids alone elsewhere. All six first sales checked",
            "in the last snapshot matched Horizon. Second sales remain hypothetical.",
        ],
        size=13.95,
        leading=18,
    )
    section(c, 341, 2, "Funding and fees", ("Blend rate curve", "Rate curve"))
    body(
        c,
        381,
        [
            f"Six hours of funding at Blend’s {limits(m.funds)}% APR cost a median {f(r['funding_usdc'], 4)} USDC",
            f"on 1,000 USDC. Rebalancing adds 1 bp, or {f(r['additional_rebalance_usdc'], 2)} USDC. A 10 bp adverse price",
            f"move raised the modeled break-even premium from {f(r['classic_be_premium_bp'], 2)} to {adverse} bp.",
        ],
        size=13.9,
        leading=18,
    )
    body(
        c,
        452,
        [
            f"Guard uses a {fmt(GUARD['median'])} XLM Testnet estimate. Staging costs {fmt(2 * CYCLE)} XLM",
            "plus two swap fees. The base case assumes zero transfer and Unborrow fees.",
            "Actual funding, overhead and the cost of failed transactions are unknown.",
        ],
        size=13.9,
        leading=18,
    )
    section(c, 526, 3, "Public quotes and overlap", ("Soroswap venues", "Soroswap venues"))
    body(
        c,
        566,
        [
            "The Soroswap API required a key. The public form showed expected amounts",
            "without a key or a ledger time. Both settings included Curve. It appeared in",
            f"{a.curve}/{a.scope_count} displayed routes. We counted no extra Curve or SDEX liquidity.",
        ],
        size=13.8,
        leading=18,
    )
    callout(
        c,
        622,
        [
            "The 60 comparisons share ten snapshots. Quotes can go stale.",
            "They establish neither trade execution nor borrower demand.",
        ],
        height=56,
        accent=MINT,
        size=13.7,
    )
    text_link(c, "Network fees", "Network fees", 0, 706, "left", 10.35)
    text_link(c, "Swap fees", "Swap fees", 114, 706, "left", 10.35)
    text_link(c, "API access", "Quote access", 222, 706, "left", 10.35)
    txt(c, W, 706, "python3 -B verify.py", 11.1, "Mono", BLUE, "right")
    c.showPage()


def render(m, root):
    dest = root / "output/pdf"
    dest.mkdir(parents=True, exist_ok=True)
    file = dest / "unborrow-dealer-economics.pdf"
    register_fonts()
    assert m.n == 10 and m.nout == 60 and m.axis.nw == 5 and m.axis.both == 30
    c = canvas.Canvas(str(file), pagesize=(PW, PH), invariant=True, initialFontName="Body", lang="en-US")
    c.setTitle("Unborrow Dealer Economics | XLM collateral and USDC repayment")
    c.setAuthor("Unborrow Research")
    c.setCreator("Unborrow Dealer Research")
    c.setDateFormatter(lambda *_: "D:20261230")
    c.setSubject("Stellar Mainnet pricing study | 29–30 December 2026 | 10 snapshots")
    for section_fn in (cover, out_page, economics, in_page, axis_page, limits_page):
        section_fn(c, m)
    c.save()
    print("Saved", file.name)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--root", type=Path, default=ROOT)
    args = p.parse_args()
    model = Results(args.root / "data")
    render(model, args.root)
    export_figures(args.root, model)
