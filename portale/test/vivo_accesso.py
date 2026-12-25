"""Prova dal vivo dell'accesso con una chiave virtuale.  python vivo_accesso.py <file con il link di invito>"""
import re
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

QUI = Path(__file__).resolve().parents[1]
FOTO = QUI / "dati" / "foto"
FOTO.mkdir(parents=True, exist_ok=True)
link = re.findall(r"http://chiave\.localhost\S+", Path(sys.argv[1]).read_text("utf-8", "replace"))[-1]
with sync_playwright() as p:
    b = p.chromium.launch(channel="chrome", args=["--no-proxy-server"])
    x = b.new_context(locale="it-CH", viewport={"width": 1280, "height": 900})
    g = x.new_page()
    c = x.new_cdp_session(g)
    c.send("WebAuthn.enable")
    c.send("WebAuthn.addVirtualAuthenticator", {"options": {"protocol": "ctap2", "transport": "usb", "hasResidentKey": True,
                                                               "hasUserVerification": True, "isUserVerified": True, "automaticPresenceSimulation": True}})
    def vedi(nome):
        g.wait_for_timeout(1500)
        print(f"[{nome}]", re.sub(r"[?].*", "?…", g.url), "|", g.inner_text("body")[:500].replace("\n", " / "))
        print("   ", [(e.inner_text() or e.get_attribute("aria-label") or "").strip() for e in g.query_selector_all("button")])
        g.screenshot(path=FOTO / f"{nome}.png")

    g.goto(link)
    g.get_by_role("button", name="Accedi").click()
    vedi("chiave1")
    x.storage_state(path=QUI / "dati" / "stato-prova.json")
    b.close()
