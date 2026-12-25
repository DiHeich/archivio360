"""Le spese della casa in un file HTML solo, da passare a chi abita nell'altro appartamento. Si apre senza Internet e senza il portale.

Parte da casa.condivisi, come il sito per l'altro appartamento: quello che lì non c'è non può finire nemmeno qui."""
import base64
import hashlib
import re
from datetime import date
from pathlib import Path

from markupsafe import Markup

from .vista_casa import MESI, SEZIONI, quadro

STATICI = Path(__file__).parent / "statici"
SCRIPT = """"use strict";
const nota = document.getElementById("nota");
function mostra(el, x, y) {
  nota.textContent = el.dataset.nota; nota.hidden = false;
  const r = nota.getBoundingClientRect();
  nota.style.left = Math.max(4, Math.min(innerWidth - r.width - 4, x - r.width / 2)) + "px";
  nota.style.top = Math.max(4, y - r.height - 14) + "px";
}
for (const el of document.querySelectorAll("[data-nota]")) {
  el.addEventListener("pointermove", e => mostra(el, e.clientX, e.clientY));
  el.addEventListener("focus", () => { const r = el.getBoundingClientRect(); mostra(el, r.x + r.width / 2, r.y + 20); });
  for (const fine of ["pointerleave", "blur"]) el.addEventListener(fine, () => { nota.hidden = true; });
}
addEventListener("hashchange", () => scrollTo(0, 0));
"""
# Ogni sezione di ogni anno è già nel file: si vede quella dell'indirizzo, e senza indirizzo la prima.
STILE = ".vista{display:none}.vista:target,body:not(:has(.vista:target)) .vista.prima{display:block}@media print{.testata,.sezioni,.schede{display:none}}"


def _dati(nome, tipo):
    return f"data:{tipo};base64,{base64.b64encode((STATICI / nome).read_bytes()).decode()}"


def _segno(sezione, anno):
    return "regole" if sezione == "regole" else f"{sezione or 'riepilogo'}-{anno}"


def _qui(html, anno):
    """I collegamenti tra le pagine diventano salti dentro il file."""
    return re.sub(r'href="/(\w*)(?:\?anno=(\d+))?"', lambda m: f'href="#{_segno(m[1], m[2] or anno)}"', html)


def pagina(modelli, condivisi, oggi=None):
    """Il file, oppure None se non c'è ancora niente da dividere."""
    if not condivisi:
        return None
    oggi = oggi or date.today()
    vista = modelli.get_template("casa_esporta_vista.html")
    primo = quadro(condivisi, "", None, oggi)["quale"]
    viste = []
    for anno in [primo, *(a for a in condivisi["anni"] if a != primo)]:
        for sezione, _ in SEZIONI:
            if sezione != "regole" or anno == primo:
                viste.append(Markup(_qui(vista.render(v=quadro(condivisi, sezione, anno, oggi), segno=_segno(sezione, anno), prima=not viste), anno)))
    stile = "".join((STATICI / n).read_text("utf-8") for n in ("stile.css", "pagine-soldi.css", "pagine-casa.css")) + STILE
    for n in ("dmsans.woff2", "youngserif.woff2"):
        stile = stile.replace(f"url({n})", f"url({_dati(n, 'font/woff2')})")
    return modelli.get_template("casa_esporta.html").render(viste=viste, stile=Markup(stile), script=Markup(SCRIPT), icona=_dati("icona.svg", "image/svg+xml"), giorno=f"{oggi.day} {MESI[oggi.month - 1]} {oggi.year}",
                                                            impronta=base64.b64encode(hashlib.sha256(SCRIPT.encode()).digest()).decode())
