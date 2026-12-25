"""Di una carta contano gli acquisti, non il pagamento della sua fattura: altrimenti la stessa spesa conta due volte.

Nel documento, «acquisti_cent» c'è solo per la fattura (o il sollecito) di una carta: è la somma degli acquisti elencati lì che non hanno una loro fattura in archivio.
"""
import re
from datetime import date

CARTA = re.compile(r"\bcart[ae]\b|card\b|\bvisa\b|\bamerican express\b|\bcembra\b|\bviseca\b", re.I)
VISIBILI = "stato IN ('archiviato','mancante')"
CONTI = "Conti e carte"
DA_PAGARE = ("Fattura", "Richiamo", "Ricevuta", "Scontrino")
ACQUISTI = ("Fattura", "Scontrino", "Ricevuta")
GIORNI = 7


def di_carta(d):
    return d["categoria"] == CONTI and bool(CARTA.search(f"{d['titolo'] or ''} {d['mittente'] or ''}"))


def collega(c, dai_movimenti=False):
    """Ricalcola quanto conta la fattura di ogni carta. Quando gli acquisti contano già dai movimenti, la fattura non conta niente."""
    docs = c.execute(f"SELECT * FROM documento WHERE {VISIBILI} AND categoria=? AND importo_cent IS NOT NULL ORDER BY data, id", (CONTI,)).fetchall()
    carte = {d["id"] for d in docs if d["tipo"] in DA_PAGARE and di_carta(d)}
    usati, quanto = set(), {}
    for i in (d["id"] for d in docs if d["id"] in carte):
        quanto[i] = 0
        if dai_movimenti:
            continue
        for m in c.execute("SELECT * FROM movimento WHERE documento=? AND importo_cent>0 ORDER BY data, id", (i,)).fetchall():
            sue = [x for x in c.execute(f"SELECT id, data FROM documento WHERE {VISIBILI} AND importo_cent=? AND COALESCE(valuta,'CHF')=? AND data IS NOT NULL AND tipo IN ({','.join('?' * len(ACQUISTI))})",
                                        (m["importo_cent"], m["valuta"], *ACQUISTI)) if x["id"] not in usati | carte]
            lontano = lambda x: abs((date.fromisoformat(x["data"]) - date.fromisoformat(m["data"])).days)
            if (sua := min(sue, key=lontano, default=None)) and lontano(sua) <= GIORNI:
                usati.add(sua["id"])
            else:
                quanto[i] += m["importo_cent"]
    for d in c.execute("SELECT id, acquisti_cent FROM documento WHERE acquisti_cent IS NOT NULL OR categoria=?", (CONTI,)).fetchall():
        if d["acquisti_cent"] != quanto.get(d["id"]):
            c.execute("UPDATE documento SET acquisti_cent=? WHERE id=?", (quanto.get(d["id"]), d["id"]))


def usate(c, anno, visibile=lambda d: True):
    """(ci sono carte in quest'anno, le carte di cui non è in archivio nessun elenco di acquisti)"""
    sue = [d for d in c.execute(f"SELECT * FROM documento WHERE {VISIBILI} AND categoria=? AND importo_cent IS NOT NULL AND substr(data,1,4)=? ORDER BY data", (CONTI, str(anno))) if d["tipo"] in (*DA_PAGARE, "Estratto conto") and di_carta(d) and visibile(d)]
    lette = {r[0] for r in c.execute("SELECT DISTINCT documento FROM movimento WHERE documento IS NOT NULL")}
    return bool(sue), sorted({d["mittente"] or d["titolo"] for d in sue if d["id"] not in lette})
