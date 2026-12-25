"""Contorni SVG e avanzamenti in millesimi di em dai TTF locali."""
import json
from pathlib import Path

from fontTools.pens.svgPathPen import SVGPathPen
from fontTools.pens.transformPen import TransformPen
from fontTools.ttLib import TTFont
from fontTools.varLib.instancer import instantiateVariableFont

root = Path(__file__).parent / "caratteri"
glyphs = {}
for key, filename in (("s", "dmsans.ttf"), ("t", "youngserif.ttf")):
    font = TTFont(root / filename)
    if key == "s":
        instantiateVariableFont(font, {"wght": 625, "opsz": 9}, inplace=True)
    scale = 1000 / font["head"].unitsPerEm
    outlines = font.getGlyphSet()
    cmap = font.getBestCmap()
    for code in [*range(32, 127), *map(ord, "àèéìòù’")]:
        glyph = outlines[cmap[code]]
        pen = SVGPathPen(outlines, ntos=lambda n: str(round(n)))
        glyph.draw(TransformPen(pen, (scale, 0, 0, -scale, 0, 0)))
        glyphs[f"{key}{code}"] = (round(glyph.width * scale), pen.getCommands())

print(json.dumps(glyphs))
