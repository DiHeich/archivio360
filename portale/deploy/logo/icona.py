"""Crea l'icona di Windows dal logo in uso.  python deploy/logo/icona.py"""
import struct
from pathlib import Path
from playwright.sync_api import sync_playwright
R = Path(__file__).resolve().parents[2]
svg, T, im = (R / "app/portale/statici/icona.svg").read_text("utf-8"), (16, 20, 24, 32, 40, 48, 64, 128, 256), []
with sync_playwright() as p:
    b = p.chromium.launch(channel="chrome"); g = b.new_page()
    for n in T:
        g.set_viewport_size({"width": n, "height": n})
        g.set_content(f"<style>*{{margin:0}}svg{{display:block;width:{n}px;height:{n}px}}</style>{svg}")
        im.append(g.screenshot(omit_background=True, clip={"x": 0, "y": 0, "width": n, "height": n}))
    b.close()
testa, corpo = struct.pack("<HHH", 0, 1, len(T)), b""
for n, d in zip(T, im):
    testa += struct.pack("<BBBBHHII", n % 256, n % 256, 0, 0, 1, 32, len(d), 6 + 16 * len(T) + len(corpo))
    corpo += d
(R / "pc/portale-blu.ico").write_bytes(testa + corpo)
