"""Prepare local WOFF2 fonts for optional report rendering. Only PDF subsets ship."""

import sys
from pathlib import Path

from fontTools.pens.cu2quPen import Cu2QuPen
from fontTools.pens.ttGlyphPen import TTGlyphPen
from fontTools.ttLib import TTFont, newTable

NAMES = ("OverusedGrotesk-Regular", "OverusedGrotesk-Medium", "LTSuperiorMono-Regular")
DEST = Path(__file__).resolve().parents[1] / "tmp/pdfs/design/ttf"


def prepare(source, name):
    (path,) = source.rglob(name + ".woff2")
    font = TTFont(path, recalcTimestamp=False)
    font.flavor = None
    if "CFF " in font:
        original = font.getGlyphSet()
        glyphs = {}
        for glyph in font.getGlyphOrder():
            pen = TTGlyphPen(None)
            original[glyph].draw(Cu2QuPen(pen, max_err=0.5, reverse_direction=True))
            glyphs[glyph] = pen.glyph()
        del font["CFF "]
        font.sfntVersion = "\0\1\0\0"
        font["glyf"] = newTable("glyf")
        font["glyf"].glyphs = glyphs
        font["glyf"].glyphOrder = font.getGlyphOrder()
        font["loca"] = newTable("loca")
        metrics = font["maxp"]
        metrics.tableVersion = 0x00010000
        metrics.maxZones = 1
        for field in (
            "maxTwilightPoints",
            "maxStorage",
            "maxFunctionDefs",
            "maxInstructionDefs",
            "maxStackElements",
            "maxSizeOfInstructions",
        ):
            setattr(metrics, field, 0)
        font["post"].formatType = 3.0
    DEST.mkdir(parents=True, exist_ok=True)
    font.save(DEST / (name + ".ttf"))
    print(name)


if __name__ == "__main__":
    for face in NAMES:
        prepare(Path(sys.argv[1]), face)
