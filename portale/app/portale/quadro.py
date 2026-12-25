"""Il quadro della salute scritto da Claude per una persona: ogni frase porta i suoi documenti, e si vede quando è superato.

Sta solo nella base dati del portale: non passa dagli agenti, dalle esportazioni o dal sito per gli ospiti.
"""
import json

from . import db


def _frasi(dati):
    """Tutte le parti che citano documenti o fonti."""
    for p in dati["punti"]:
        yield p
        yield from p["dettagli"]
    yield dati["passo"]
    yield dati["bene"]
    yield from dati["domande"]
    yield from dati["limiti"]


def salva(c, persona, dati, documenti):
    """Registra il quadro. `documenti` sono quelli della cartella letti per scriverlo: gli altri, dopo, lo rendono superato."""
    citati = {id_ for f in _frasi(dati) for id_ in f.get("documenti", [])}
    ignoti = sorted(id_ for id_ in citati if not c.execute("SELECT 1 FROM documento WHERE id=?", (id_,)).fetchone())
    if ignoti:
        raise ValueError("Documenti che non ci sono: " + ", ".join(ignoti))
    if any(not f["url"].startswith("https://") for f in dati["fonti"]) or any(not 0 <= n < len(dati["fonti"]) for f in _frasi(dati) for n in f.get("fonti", [])):
        raise ValueError("Una fonte non è valida")
    with db.transazione(c):
        db.scrivi_impostazione(c, f"quadro_salute:{persona}", json.dumps(dati | {"letti": sorted(documenti)}, ensure_ascii=False))
        db.annota(c, "Claude", f"Quadro della salute di {persona} scritto dopo aver letto {len(documenti)} documenti", None)


def leggi(c, persona, visibili):
    """Il quadro da mostrare, con i documenti citati e quanti ne sono arrivati dopo. None se non c'è."""
    testo = db.leggi_impostazione(c, f"quadro_salute:{persona}")
    if not testo:
        return None
    dati = json.loads(testo)
    letti = set(dati["letti"])
    for f in _frasi(dati):
        f["fogli"] = [d for id_ in f.get("documenti", []) if (d := c.execute("SELECT id,titolo,data FROM documento WHERE id=?", (id_,)).fetchone())]
        f["da"] = [dati["fonti"][n] for n in f.get("fonti", [])]
    return dati | {"nuovi": sum(d["id"] not in letti for d in visibili)}
