"""Unborrow research typography and the two figures. Coordinates run from the top down."""

from __future__ import annotations

import math
import subprocess
from pathlib import Path
from statistics import median, quantiles
from tempfile import TemporaryDirectory

from reportlab.lib.colors import HexColor
from reportlab.pdfbase import pdfmetrics as fm
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas

FONTS = Path(__file__).resolve().parents[1] / "tmp/pdfs/design/ttf"
BG, PANEL, GRID = "#111B2B", "#19263A", "#465D7A"
WHITE, MUTED, BLUE, MINT = "#EEF5FF", "#B3C5DC", "#91BCFF", "#63DEB2"
W, H = 516, 194


def register_fonts():
    for tag, name in (
        ("Body", "OverusedGrotesk-Regular"),
        ("Display", "OverusedGrotesk-Medium"),
        ("Mono", "LTSuperiorMono-Regular"),
    ):
        fm.registerFont(TTFont(tag, str(FONTS / (name + ".ttf"))))


def txt(
    c,
    x,
    y,
    label,
    size=14,
    font="Body",
    color=WHITE,
    align="left",
    maxwidth=None,
    *,
    tracking=None,
    weight=None,
):
    s = str(label)
    if tracking is None:
        tracking = {"Body": -0.0035, "Display": -0.018, "Mono": 0.037}[font] * size
    if weight is None:
        weight = {"Body": 0, "Display": 0.018, "Mono": 0.012}[font] * size
    width = fm.stringWidth(s, font, size) + max(0, len(s) - 1) * tracking
    if maxwidth is not None and width > maxwidth + 0.02:
        raise ValueError(f"{s!r} needs {width:.2f} pt but has {maxwidth:.2f}")
    start = x - {"left": 0, "right": 1, "center": 0.5}[align] * width
    c.saveState()
    c.setLineJoin(1)
    c.setFillColor(HexColor(color))
    c.setStrokeColor(HexColor(color))
    t = c.beginText(start, -y)
    t.setFont(font, size)
    t.setCharSpace(tracking)
    if weight:
        c.setLineWidth(weight)
        t.setTextRenderMode(2)
    t.textOut(s)
    c.drawText(t)
    c.restoreState()
    return width


def line(c, x0, y0, x1, y1, color=GRID, weight=0.92, dots=False):
    c.saveState()
    c.setStrokeColor(HexColor(color))
    c.setLineWidth(weight)
    c.setLineCap(1)
    if dots:
        c.setDash(0.1, 4.1)
    c.line(x0, -y0, x1, -y1)
    c.restoreState()


def rule(c, y, left=0, right=W, weight=0.9):
    line(c, left, y, right, y, GRID, weight, True)


def logo(c, x, y, width=18):
    outlines = (
        ((0, 0), (7.5, 0), (7.5, 20.1), (18.7, 20.1), (12.8, 27.5), (3.1, 27.5), (1.2, 26.8), (0, 24.8)),
        ((21.5, 0), (29, 0), (29, 24.7), (27.8, 26.8), (26, 27.5), (17.3, 27.5), (21.5, 22.2)),
    )
    c.setFillColor(HexColor(BLUE))
    for outline in outlines:
        p = c.beginPath()
        for i, (dx, dy) in enumerate(outline):
            (p.lineTo if i else p.moveTo)(x + dx * width / 29, -y - dy * width / 29)
        p.close()
        c.drawPath(p, stroke=0, fill=1)


def mark(c, x, y, color, kind="dot", size=2.7):
    c.saveState()
    c.setFillColor(HexColor(color))
    c.setStrokeColor(HexColor(color))
    if kind == "dot":
        c.circle(x, -y, size, stroke=0, fill=1)
    if kind == "ring":
        c.setLineWidth(1.5)
        c.setFillColor(HexColor(BG))
        c.circle(x, -y, size, stroke=1, fill=1)
    if kind == "square":
        c.rect(x - size, -y - size, size * 2, size * 2, stroke=0, fill=1)
    if kind == "diamond":
        c.translate(x, -y)
        c.rotate(45)
        c.rect(-size, -size, size * 2, size * 2, stroke=0, fill=1)
    c.restoreState()


def ticks(values, target=6):
    lo, hi = min(0, min(values)), max(0, max(values))
    raw = (hi - lo) / target or 1
    base = 10 ** math.floor(math.log10(raw))
    step = min((1, 2, 2.5, 5, 10), key=lambda p: abs(math.log(p * base / raw))) * base
    left, right = math.floor(lo / step), math.ceil(hi / step)
    return [step * i for i in range(left, right + 1)]


def scale(c, values, lo, hi, bottom=174, top=39):
    steps = ticks(values)

    def x(v):
        return lo + (hi - lo) * (v - steps[0]) / (steps[-1] - steps[0])

    for step in steps:
        line(
            c,
            x(step),
            top,
            x(step),
            bottom,
            MUTED if step == 0 else GRID,
            0.84 if step == 0 else 0.7,
            step != 0,
        )
        txt(
            c,
            x(step),
            bottom + 14,
            f"{step:g}".replace("-", "−"),
            10.8,
            "Body",
            WHITE if step == 0 else MUTED,
            "center",
        )
    return x


def num(v):
    return (f"{v:+.1f}" if abs(v) >= 0.05 else "0.0").replace("-", "−")


def chart(c, model, number):
    """Preserve the paired full ranges, medians and inclusive interquartile intervals."""
    is_cost = number == 1
    if is_cost:
        a, b = "soroban_extra_vs_classic_bp", "all_extra_vs_classic_bp"
        data = [(d, model.vals("exact_out", a, d), model.vals("exact_out", b, d)) for d in model.sizes]
        legends = ("Soroban-only", "All-routes")
        symbols = ("dot", "square")
        heads = ("SOROBAN", "ALL")
        caption = "Lines show ranges. Marks show medians."
        axis = "Extra XLM vs Classic, bp"
    else:
        data = [
            (
                d,
                model.vals("exact_in", "net_profit_bp", d, venue="Classic", test="PLUS5"),
                model.vals("exact_in", "classic_net_at_lock_bp", d, venue="Classic", test="PLUS5"),
            )
            for d in model.sizes
        ]
        legends = ("Fresh best path", "Initial direct")
        symbols = ("ring", "diamond")
        heads = ("FRESH BP", "GAINS")
        caption = "Range, middle 50% and median"
        axis = "Net dealer margin, bp of debt"
    for j, (label, symbol, col) in enumerate(zip(legends, symbols, (MINT, BLUE))):
        x = 4 + j * 114
        mark(c, x, 8, col, symbol, 3.0 if not j else 2.7)
        txt(c, x + 10, 12, label, 12.3, "Display", col, maxwidth=98)
    txt(c, W, 12, caption, 11.9, "Body", MUTED, "right", 272)
    left, right = 65, 376
    txt(c, 0, 33, "USDC", 10.25, "Mono", MUTED)
    txt(c, (left + right) / 2, 33, axis, 11.5, "Body", MUTED, "center")
    txt(c, 455, 33, heads[0], 10.25, "Mono", MINT, "right")
    txt(c, W, 33, heads[1], 10.25, "Mono", BLUE if is_cost else MUTED, "right")
    rule(c, 40)
    x = scale(c, [p for _, aa, bb in data for p in aa + bb], left, right)
    for i, (d, aa, bb) in enumerate(data):
        y = 51 + 22.4 * i
        txt(c, 0, y + 4.4, f"{d:,}", 13.4, "Display")
        if i < 5:
            rule(c, y + 11.2, weight=0.65)
        for j, (v, col, sym) in enumerate(zip((aa, bb), (MINT, BLUE), symbols)):
            if not v:
                continue
            yy = y + (-3.7 if j == 0 else 3.7)
            line(c, x(min(v)), yy, x(max(v)), yy, col, 1.14)
            for end in (min(v), max(v)):
                line(c, x(end), yy - 1.9, x(end), yy + 1.9, col, 0.86)
            if not is_cost and len(v) > 1:
                q1, _, q3 = quantiles(v, n=4, method="inclusive")
                line(c, x(q1), yy, x(q3), yy, col, 3.8)
            mark(c, x(median(v)), yy, col, sym, 2.85 if j == 0 else 2.35)
        txt(c, 455, y + 4.3, num(median(aa)), 13.4, "Display", MINT, "right", 64)
        last = num(median(bb)) if is_cost else f"{sum(v > 0 for v in aa)}/{len(aa)}"
        txt(c, W, y + 4.3, last, 13.4, "Display", BLUE if is_cost else WHITE, "right", 53)
    rule(c, 174)


def export_figures(root, model):
    dest = root / "charts"
    dest.mkdir(exist_ok=True, parents=True)
    titles = ("Soroswap vs Classic", "Dealer margin after a fresh quote")
    with TemporaryDirectory() as td:
        for i, name in enumerate(("route_cost", "dealer_margin"), 1):
            tmp = f"{td}/chart.pdf"
            c = canvas.Canvas(tmp, pagesize=(W + 64, H + 92), invariant=True, initialFontName="Body")
            c.setFillColor(HexColor(BG))
            c.rect(0, 0, W + 64, H + 92, fill=1, stroke=0)
            c.translate(32, H + 92)
            logo(c, 0, 17)
            txt(c, 28, 33, titles[i - 1], 20, "Display", maxwidth=345)
            txt(
                c,
                W,
                32,
                "XLM / USDC  EXACT_OUT" if i == 1 else "CLASSIC  /  +5 BP TARGET",
                10.9,
                "Mono",
                BLUE,
                "right",
            )
            rule(c, 46, weight=1.1)
            c.translate(0, -54)
            chart(c, model, i)
            rule(c, H + 4)
            txt(c, 0, H + 23, "UNBORROW   /   " + model.short_date.upper(), 9.6, "Mono", BLUE)
            txt(
                c,
                W,
                H + 23,
                f"{model.n} snapshots per size. Indicative quotes only.",
                11.6,
                "Body",
                MUTED,
                "right",
            )
            c.showPage()
            c.save()
            subprocess.run(
                ["pdftoppm", "-singlefile", "-png", "-r", "216", tmp, str(dest / name)], check=True
            )
