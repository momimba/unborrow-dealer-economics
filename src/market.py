"""Public quote parsing, integer book walks and conditional two-stage repayment."""

from __future__ import annotations

import gzip
import json
import re
from copy import copy
from dataclasses import dataclass
from datetime import datetime
from decimal import ROUND_CEILING
from decimal import Decimal as Dec
from fractions import Fraction
from pathlib import Path
from statistics import median
from urllib.parse import parse_qs, urlsplit

ROOT = Path(__file__).resolve().parents[1]
RAW = ROOT / "raw"
S = 10**7
R = 10**12
BPS = 10_000
ISSUER = "GA5ZSEJYB37JRC5AVCIA5MOP4RHTM335X2KGX3IHOJAPP5RE34K4KZVN"
ASSETS = {
    "X": "CAS3J7GYLGXMF6TDJBBYYSE3HQ6BBSMLNUQ34T6TZMYMW2EVH34XOWMA",
    "U": "CCW67TSZV3SSS2HXMBQ5JFGCKJNXKZM7UQUWUZPUTHXSTZLEO7SJMI75",
}
POOL = "CBAKAZUEJBAFA2DCGBRS2WKJT3FNIMJBHTFL76AY7XMAVEINQNNIQWAO"
V = ("Classic", "Soroban-only", "All-routes")
SCOPE = {
    V[1]: ["Soroswap", "Aqua", "Sushi", "Curve"],
    V[2]: ["Soroswap", "Aqua", "Sushi", "SDEX", "Curve"],
}
PRIORITY = ("middle", "before", "after")


def read(file):
    with (gzip.open if str(file).endswith(".gz") else open)(file, "rt", encoding="utf8") as f:
        return json.load(f)


A = read(ROOT / "assumptions.json")
SIZES = A["debt_usdc"]
FIXED = read(RAW / "fixed_payouts.json")["xlm"]
FEE = read(RAW / "fee_inputs.json")


def ceil(n, d):
    return -(-n // d)


def ceiling(n):
    return int(Dec(n).to_integral_value(rounding=ROUND_CEILING))


def atom(x):
    t = str(x).replace(",", "")
    if not re.fullmatch(r"[0-9]+(?:\.[0-9]{1,7})?", t):
        raise ValueError(f"Bad seven-decimal quantity {x}")
    return int(Dec(t) * S)


def fmt(n):
    return f"{Dec(n) / S:.7f}"


def dec(n, places=6):
    return f"{Dec(n):.{places}f}"


def delta_bps(a, b):
    return (Dec(a) / Dec(b) - 1) * BPS


def timepoint(s):
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


def elapsed(s, t):
    return Dec(str((timepoint(t) - timepoint(s)).total_seconds()))


def median_int(xs):
    n = median(xs)
    assert int(n) == n
    return int(n)


CYCLE = sum(median_int(v) for v in FEE["mainnet_historical_stroops"].values())
GUARD_SAMPLE = [atom(p) for _, p in FEE["guard_v21_testnet_ledger_and_net_xlm"]]
GUARD = {
    "median": median_int(GUARD_SAMPLE),
    "legacy": int(FEE["legacy_testnet"]["stroops"]),
    "max": max(GUARD_SAMPLE),
}


def apr_from_reserve(res):
    """Blend V2 at stored balances, before a fresh accrual. Rate units = 1e-7."""
    c = res["config"]
    z = {k: int(v) for k, v in res["data"].items()}
    borrowed = ceil(z["d_rate"] * z["d_supply"], R)
    supply = z["b_rate"] * z["b_supply"] // R
    u = min(S, ceil(borrowed * S, supply))
    k, t = c["util"], 9_500_000

    def slope(a, b, m):
        return ceil(ceil(a * S, b) * m, S)

    base = c["r_base"]
    excess = 0
    if u <= k:
        base += slope(u, k, c["r_one"])
    elif u <= t:
        base += c["r_one"] + slope(u - k, t - k, c["r_two"])
    else:
        base += c["r_one"] + c["r_two"]
        excess = slope(u - t, S - t, c["r_three"])
    return u, ceil(base * z["ir_mod"], S) + excess


class Inputs:
    def __init__(self, path):
        m = read(path / "context.json")
        self.meta = m
        self.path = path
        self.win = path.name
        assert m["window"] == self.win and m["fixed"] == FIXED
        assert m["app"] == "https://app.soroswap.finance/"
        assert (
            m["rpc"]["net"]["result"]["passphrase"] == "Public Global Stellar Network ; September 2015"
        )
        pool = m["rpc"]["decoded"]
        self.pool = pool
        assert pool["pool"] == POOL and pool["ledger"] == m["header"]["data"]["sequence"]
        assert pool["wasm"] == "a41fc53d6753b6c04eb15b021c55052366a4c8e0e21bc72700f461264ec1350e"
        for i, k in enumerate(("X", "U")):
            assert pool[k]["asset"] == ASSETS[k] and pool[k]["config"]["index"] == i
            assert pool[k]["config"]["enabled"] and pool[k]["config"]["decimals"] == 7
        assert pool["config"]["status"] == 0, "Revisit active-pool premise"
        self.util, self.apr = apr_from_reserve(pool["U"])
        assert fmt(self.apr) == m["apr"] and fmt(self.util) == m["utilization"]
        assert m["guardXlm"] == fmt(GUARD["median"]) and m["classicCycleExSwapXlm"] == fmt(CYCLE)
        self.classic = int(m["rpc"]["stats"]["result"]["inclusionFee"]["p50"])
        self.soroban_inc = int(m["rpc"]["stats"]["result"]["sorobanInclusionFee"]["p50"])
        self.soroban = self.soroban_inc + atom(A["soroban_resource_xlm_per_swap"])
        self.stage_fee = (CYCLE + self.classic) * 2
        for size, h in zip(SIZES, m["strictReceive"], strict=True):
            best, _ = path_best(h, "out", size * S)
            assert m["initial"][str(size)] == fmt(best)
            if path.name == "w01":
                assert FIXED[str(size)] == fmt(best)

    def hedge(self, q):
        if q.venue == V[0]:
            return self.classic
        if q.family == V[0]:
            return 2 * self.classic  # SDEX via Soroswap adds a fee payment
        return self.soroban


@dataclass(frozen=True)
class Level:
    usdc: int
    n: int
    d: int

    @property
    def price(self):
        return Dec(self.n) / self.d


def level(b):
    return Level(atom(b["amount"]), int(b["price_r"]["n"]), int(b["price_r"]["d"]))


class ThinBook(ValueError):
    pass


@dataclass(frozen=True)
class ClassicPool:
    """Public Classic constant product reserves at an explicitly covered ledger."""

    x: int
    y: int
    last_change: int
    observed: int
    source: str

    @classmethod
    def parse(cls, raw, source):
        assert raw["url"] == "https://horizon.stellar.org/liquidity_pools?reserves=native,USDC:" + ISSUER
        (one,) = raw["data"]["_embedded"]["records"]
        assert one["type"] == "constant_product" and one["fee_bp"] == 30
        assert one["id"] == "a468d41d8e9b8f3c7209651608b74b7db7ac9952dcae0cdf24871d1d9c7b0088"
        x, y = one["reserves"]
        assert x["asset"] == "native" and y["asset"] == "USDC:" + ISSUER
        assert 0 < one["last_modified_ledger"] <= raw["ledger"]
        return cls(
            atom(x["amount"]), atom(y["amount"]), one["last_modified_ledger"], raw["ledger"], source
        )

    def input_for(self, y):
        assert 0 <= y < self.y
        return ceil(self.x * y * BPS, (self.y - y) * (BPS - 30))

    def output_for(self, x):
        assert x >= 0
        return (self.y * x * (BPS - 30)) // (self.x * BPS + x * (BPS - 30))

    def filled(self, x, y):
        assert self.input_for(y) == x
        return ClassicPool(self.x + x, self.y - y, self.last_change, self.observed, self.source)


class Book:
    def __init__(self, response, pools=()):
        b = response["data"]
        self.end = response.get("ended")
        assert b["base"]["asset_type"] == "native"
        assert b["counter"]["asset_code"] == "USDC" and b["counter"]["asset_issuer"] == ISSUER
        self.ledger = response["ledger"]
        eligible = [p for p in pools if p.last_change <= self.ledger <= p.observed]
        assert len({(p.x, p.y) for p in eligible}) <= 1
        self.lp = min(eligible, key=lambda z: z.observed, default=None)
        self.bids = tuple(map(level, b["bids"]))
        self.bid = self.bids[0].price
        ask = level(b["asks"][0])
        self.ask = ask.price
        self.ask_fraction = Fraction(ask.n, ask.d)
        self.mid = (self.bid + self.ask) / 2
        assert self.ask >= self.bid > 0
        assert all(i.price >= j.price for i, j in zip(self.bids, self.bids[1:]))
        self.depth = sum(bid.usdc for bid in self.bids)

    def bids_only(self):
        b = copy(self)
        b.lp = None
        return b

    def route(self, *targets):
        """One venue per operation. Update only the side actually used by each leg."""
        pool = self.lp
        spent_on_book = []
        legs = []
        for target in targets:
            offer = self.buy_bids(*spent_on_book, target)[-1]
            if pool and target < pool.y and (swap := pool.input_for(target)) < offer:
                pool = pool.filled(swap, target)
                legs.append(("Pool", swap))
            else:
                spent_on_book.append(target)
                legs.append(("Bids", offer))
        return legs

    def buy(self, *targets):
        if self.lp is None:
            return self.buy_bids(*targets)
        if len(targets) == 1:
            y = targets[0]
            x = self.buy_bids(y)[0]
            return (min(x, self.lp.input_for(y)) if y < self.lp.y else x,)
        return tuple(x for _, x in self.route(*targets))

    def buy_bids(self, *targets):
        """Strict receive. Keep unspent USDC at a partly consumed bid for the next tranche."""
        i, left, sales = 0, self.bids[0].usdc, []
        for target in targets:
            assert target > 0
            x = 0
            while target > 0:
                if i == len(self.bids):
                    raise ThinBook("Do not extrapolate the last bid")
                bid = self.bids[i]
                take = min(target, left)
                x += ceil(take * bid.d, bid.n)
                left -= take
                target -= take
                if left == 0:
                    i += 1
                    if i < len(self.bids):
                        left = self.bids[i].usdc
            sales.append(x)
        return tuple(sales)

    def levels(self, target):
        for i, bid in enumerate(self.bids, 1):
            target -= bid.usdc
            if target <= 0:
                return i
        raise ThinBook

    def sell(self, x):
        bid = self.sell_bids(x)
        return max(bid, self.lp.output_for(x)) if self.lp else bid

    def sell_bids(self, x):
        """Integer inverse of the one-shot buy cost. Floor the last partial bid."""
        assert x >= 0
        total = 0
        for bid in self.bids:
            needed = ceil(bid.usdc * bid.d, bid.n)
            if x < needed:
                return total + x * bid.n // bid.d
            x -= needed
            total += bid.usdc
            if x == 0:
                return total
        raise ThinBook("Input exceeds observed depth")


def path_best(h, mode, amount):
    u = urlsplit(h["url"])
    assert u.netloc == "horizon.stellar.org" and u.scheme == "https"
    params = parse_qs(u.query)
    if mode == "out":
        assert u.path == "/paths/strict-receive" and params["source_assets"] == ["native"]
        assert params["destination_asset_issuer"] == [ISSUER] and params["destination_asset_code"] == [
            "USDC"
        ]
        assert atom(params["destination_amount"][0]) == amount
    else:
        assert u.path == "/paths/strict-send" and params["source_asset_type"] == ["native"]
        assert (
            params["destination_assets"] == ["USDC:" + ISSUER]
            and atom(params["source_amount"][0]) == amount
        )
    results = []
    for r in h["data"]["_embedded"]["records"]:
        assert r["source_asset_type"] == "native" and r["destination_asset_code"] == "USDC"
        assert r["destination_asset_issuer"] == ISSUER
        x, y = atom(r["source_amount"]), atom(r["destination_amount"])
        assert (y if mode == "out" else x) == amount
        via = [v.get("asset_code", "XLM") for v in r["path"]]
        results.append((x if mode == "out" else y, " > ".join(["XLM", *via, "USDC"])))
    if not results:
        raise ValueError("Missing Horizon quote")
    return (min if mode == "out" else max)(results, key=lambda a: a[0])


@dataclass(frozen=True)
class Quote:
    venue: str
    x: int
    y: int
    route: str
    family: str
    platform: str
    start: str
    end: str
    ui_impact: str = ""

    @property
    def vwap(self):
        return Dec(self.y) / self.x

    @property
    def legs(self):
        # The same two AMM allocations can be displayed in either order.
        return tuple(sorted(self.route.split(" | ")))


def parse_app(q, mode, amount):
    v = q["venue"].capitalize()
    assert q["protocols"] == SCOPE[v] and q["mode"] == mode
    text = q["txt"]
    assert re.search(r"Sell\s+XLM\s+.*\s+0 XLM\s+Buy\s+USDC\s+.*\s+0 USDC", text)
    assert "Connect Wallet" in text
    x, y = map(atom, q["io"])
    assert x > 0 and y > 0 and (y if mode == "out" else x) == amount
    match = re.search(r"Expected (input|output)\s+([0-9.,]+)", text)
    assert match[1] == ("input" if mode == "out" else "output")
    assert atom(match[2]) == (x if mode == "out" else y)
    route = " | ".join(
        p.strip() for p in text.split("Path\n")[1].split("Platform")[0].splitlines() if p.strip()
    )
    platform = "+".join(text.split("Platform")[1].split("Connect Wallet")[0].split())
    family = V[0] if platform.upper() == "SDEX" else "Soroban"
    assert bool(route) and bool(platform)
    assert ("SDEX" in route.upper()) == (family == V[0])
    assert not (v == V[1] and family == V[0])
    assert set(platform.split("+")) <= {p.upper() for p in SCOPE[v]}
    impact = re.search(r"Price Impact\s+([^\n]+)", text)
    return Quote(v, x, y, route, family, platform, q["start"], q["end"], impact[1] if impact else "")


class Pair:
    """One public quote from each mode and the three Horizon brackets."""

    def __init__(self, ctx, size, kind):
        f = ctx.path / f"{size}-{kind}.json.gz"
        a = read(f)
        self.file = f.relative_to(ROOT).as_posix()
        self.ctx, self.size, self.D, self.kind = ctx, size, size * S, kind
        plan = a["plan"]
        assert (ctx.win, size, kind) == (plan["window"], plan["d"], plan["kind"])
        self.mode = plan["mode"]
        self.amount = atom(plan["amount"])
        assert self.mode == ("in" if kind in ("PLUS5", "FIXED") else "out")
        if kind == "FIXED":
            assert self.amount == atom(FIXED[str(size)])
        if kind == "OUT":
            assert self.amount == self.D
        if kind == "HALF":
            assert self.amount * 2 == self.D
        if kind == "GROSS":
            assert self.amount == self.D + ceil(self.D * ctx.apr * 6, S * 8760) + self.D // BPS
        self.app = [parse_app(a[n], self.mode, self.amount) for n in ("first", "second")]
        assert plan["order"] == [q.venue.lower() for q in self.app]
        assert set(q.venue for q in self.app) == set(V[1:])
        self.bracket = {}
        for tag in ("before", "middle", "after"):
            h = a[tag]["path"]
            z, via = path_best(h, self.mode, self.amount)
            assert z == atom(a[tag]["best"])
            x, y = (z, self.amount) if self.mode == "out" else (self.amount, z)
            self.bracket[tag] = Quote(V[0], x, y, via, V[0], "Horizon", h["started"], h["ended"])
        seq = [
            self.bracket["before"],
            self.app[0],
            self.bracket["middle"],
            self.app[1],
            self.bracket["after"],
        ]
        self.start, self.end = seq[0].start, seq[-1].end
        self.span = elapsed(self.start, self.end)
        assert all(timepoint(t.start) <= timepoint(t.end) for t in seq)
        assert all(timepoint(old.end) <= timepoint(new.start) for old, new in zip(seq, seq[1:]))
        # Keep the central price. If a ledger rolled, first seek its book in the adjacent reads.
        # Move price and book together only when no book for the central ledger was seen.
        matches = [
            (p, b)
            for p in PRIORITY
            for b in PRIORITY
            if a[p]["path"]["ledger"] == a[b]["book"]["ledger"]
        ]
        self.aligned = bool(matches)
        self.ref, self.bookref = matches[0] if matches else ("middle", "middle")
        pools = []
        separate = ctx.path / "constant_product.json"
        if separate.exists():
            pools.append(ClassicPool.parse(read(separate), separate.relative_to(ROOT).as_posix()))
        for tag in self.bracket:
            for name in ("pool", "earlierPool"):
                if name in a[tag]:
                    pools.append(ClassicPool.parse(a[tag][name], self.file + "#" + tag + "." + name))
        self.books = {tag: Book(a[tag]["book"], pools) for tag in self.bracket}
        self.book = self.books[self.bookref]
        self.h = a[self.ref]["path"]
        self.ledger = self.h["ledger"]
        self.classic = self.bracket[self.ref]
        # A path payment with an intermediate asset can beat the direct book and pool.
        # Keep the actual best quote. Interrogate the direct alternative separately.
        direct = [r for r in self.h["data"]["_embedded"]["records"] if not r["path"]]
        self.direct = None
        if direct:
            (r,) = direct
            self.direct = Quote(
                V[0],
                atom(r["source_amount"]),
                atom(r["destination_amount"]),
                "XLM > USDC",
                V[0],
                "Horizon",
                self.classic.start,
                self.classic.end,
            )
            assert self.classic.y >= self.direct.y and self.classic.x <= self.direct.x
        self.indirect = self.classic.route != "XLM > USDC"
        self.quotes = {q.venue: q for q in (self.classic, *self.app)}
        self.stable = len(set((q.x, q.y, q.route) for q in self.bracket.values())) == 1
        self.range_bps = delta_bps(
            max(q.vwap for q in self.bracket.values()), min(q.vwap for q in self.bracket.values())
        )
        self.residual = (
            self.book.buy(self.classic.y)[0] - self.classic.x
            if self.mode == "out"
            else self.book.sell(self.classic.x) - self.classic.y
        )
        self.bid_residual = (
            self.book.buy_bids(self.classic.y)[0] - self.classic.x
            if self.mode == "out"
            else self.book.sell_bids(self.classic.x) - self.classic.y
        )
        self.direct_residual = self.direct_bid_residual = None
        self.direct_match = "No direct record"
        if self.direct:
            difference = (
                self.direct.x - self.classic.x if self.mode == "out" else self.direct.y - self.classic.y
            )
            self.direct_residual = self.residual - difference
            self.direct_bid_residual = self.bid_residual - difference
            self.direct_match = (
                "Unexplained"
                if not self.aligned or abs(self.direct_residual) > 10
                else "Pool"
                if abs(self.direct_bid_residual) > 10
                else "Bids"
            )
        self.replicated = self.aligned and not self.indirect and abs(self.residual) <= 10
        self.match = "Multi-hop" if self.indirect else self.direct_match
        self.gap_sec = max(
            (
                abs(elapsed(self.classic.start, q.start) + elapsed(self.classic.end, q.end)) / 2
                for q in self.app
            )
        )
        self.ledger_list = [a[w]["path"]["ledger"] for w in ("before", "middle", "after")]
        self.middle = self.bracket["middle"]

    def label(self):
        allq = self.quotes[V[2]]
        if allq.family == V[0]:
            return "Classic via Soroswap"
        if allq.legs == self.quotes[V[1]].legs:
            return "Same Soroban split"
        if self.shared():
            return "Different split with shared venue"
        return "Other Soroban venues"

    def shared(self):
        """Platform name overlap is visible, exact pool identifiers usually are not."""
        left, right = (set(self.quotes[v].platform.upper().split("+")) for v in V[1:])
        return "+".join(sorted(left & right))


@dataclass(frozen=True)
class Cost:
    name: str
    hours: Dec
    apr: Dec
    rb_bps: Dec
    fixed: int
    fund: int
    rb: int
    loss_bps: Dec
    guard: int

    @property
    def expenses(self):
        return self.fund + self.rb + self.fixed

    def gross(self, D):
        return ceiling(Dec(D + self.expenses) * BPS / (BPS - self.loss_bps))

    def apply_loss(self, y):
        return int(Dec(y) * (BPS - self.loss_bps) / BPS)


def costs(ctx, D, sc):
    hours = Dec(sc["hours"])
    apr = Dec(ctx.apr) / S if sc["apr"] == "pool" else Dec(sc["apr"])
    rb_bps = Dec(sc["rebalance_bps"])
    fixed = atom(sc.get("fixed_usdc", "0"))
    return Cost(
        sc["name"],
        hours,
        apr,
        rb_bps,
        fixed,
        ceiling(D * apr * hours / 8760),
        ceiling(D * rb_bps / BPS),
        Dec(sc.get("loss_bps", "0")),
        GUARD[sc.get("guard", "median")],
    )


class Stage:
    """Synthetic fixed-USDC liability, with integer XLM collateral and pool checks."""

    def __init__(self, pair, debt=None, book=None):
        p = pair.ctx.pool
        X = p["X"]
        self.ctx = pair.ctx
        self.book = pair.book if book is None else book
        self.D = pair.D if debt is None else debt
        self.fee = self.ctx.stage_fee
        self.xprice = int(self.book.mid * S)
        self.cf, self.lf = X["config"]["c_factor"], p["U"]["config"]["l_factor"]
        self.minimum = int(p["config"]["min_collateral"])
        self.b_rate = int(X["data"]["b_rate"])
        self.bsupply = int(X["data"]["b_supply"])
        self.cash = int(X["cash"])
        self.borrowed = ceil(int(X["data"]["d_supply"]) * int(X["data"]["d_rate"]), R)
        self.Drate = int(p["U"]["data"]["d_rate"])
        # Normalize the economic debt to D. Also report the nearest lower representable payoff.
        self.dshares = self.D * R // self.Drate
        self.dust = self.D - ceil(self.dshares * self.Drate, R)
        assert 0 <= self.dust <= 1
        d1 = self.dshares // 2
        self.share_tranche_excess = (
            ceil(d1 * self.Drate, R) + ceil((self.dshares - d1) * self.Drate, R) - (self.D - self.dust)
        )
        assert self.share_tranche_excess in (0, 1)
        self.init_shares = self.required(self.D, atom(A["synthetic_initial_hf"]))
        self.initial = self.val(self.init_shares)
        self.hf0 = self.hf(self.init_shares, self.D)
        self.legs = self.book.route(self.D // 2, self.D - self.D // 2)
        self.x1, self.x2 = (x for _, x in self.legs)
        self.once = self.book.buy(self.D)[0]
        self.headroom = self.val(self.init_shares - self.required(self.D, atom(A["min_hf"])))
        self.single_blocked = self.once > self.headroom
        self.s1 = self.init_shares - self.burn(self.x1)
        self.s2 = self.s1 - self.burn(self.x2)
        self.hf1 = self.hf(self.s1, self.D)
        self.hf2 = self.hf(self.s2, self.D - self.D // 2)
        self.liquid = self.available(self.x1, self.init_shares - self.s1) and self.available(
            self.x1 + self.x2, self.init_shares - self.s2
        )
        self.feasible = (
            min(self.hf1, self.hf2) >= atom(A["min_hf"])
            and self.effective(self.s2) >= self.minimum
            and self.liquid
        )
        self.spent = self.initial - self.val(self.s2)
        self.total = self.spent + self.fee
        repeated_burn = 2 * self.burn(self.book.buy(self.D // 2)[0])
        self.refilled = self.initial - self.val(self.init_shares - repeated_burn) + self.fee
        self.one_shot_error = self.x1 + self.x2 - self.once
        if not self.book.lp:
            assert 0 <= self.one_shot_error <= 1
        assert 0 <= self.spent - self.x1 - self.x2 <= 4

    def available(self, amount, burn):
        return (
            amount <= self.cash
            and burn <= self.init_shares
            and self.borrowed * S <= self.val(self.bsupply - burn) * (S - 1)
        )

    def burn(self, amount):
        return ceil(amount * R, self.b_rate)

    def val(self, shares):
        return shares * self.b_rate // R

    def effective(self, shares):
        return self.val(shares) * self.cf // S * self.xprice // S

    def hf(self, shares, debt):
        return self.effective(shares) * S // ceil(debt * S, self.lf)

    def required(self, debt, hf_target):
        value = max(self.minimum, ceil(hf_target * ceil(debt * S, self.lf), S))
        return self.burn(ceil(ceil(value * S, self.xprice) * S, self.cf))

    def spend(self, payout):
        return self.initial - self.val(self.init_shares - self.burn(payout))

    def cap(self, guard):
        # Largest wallet-fee-adjusted atomic payout consistent with the same final XLM.
        min_left = self.initial - self.total + guard
        cap = self.val(self.init_shares - self.burn(min_left))
        assert self.spend(cap) + guard <= self.total < self.spend(cap + 1) + guard
        return cap

    def premium_bp(self, payout, guard):
        return Dec(self.spend(payout) + guard - self.total) * self.book.mid * BPS / self.D

    def premium_usdc(self, payout, guard):
        return Dec(self.spend(payout) + guard - self.total) * self.book.mid / S
