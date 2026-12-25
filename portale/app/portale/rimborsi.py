"""I rimborsi di un'assicurazione tolti dalle spese, senza toglierli due volte.

La scheda di un conteggio dice quanto è tornato e per quale fattura («rimborso»). Si toglie solo se quella fattura è contata:
mai più del suo importo, nell'anno e nella voce della fattura, e solo se l'accredito in banca non è già tolto da sé.
"""
import json
import re
from collections import defaultdict
from decimal import ROUND_HALF_UP, Decimal

from . import acquisti, costi
from .archivio import Rifiutato

MESSAGGIO = "rimborso non è valido: serve un importo maggiore di zero, e «fatture» con i codici o «spesa» con il totale della fattura"
PRIMA, DOPO = 400, 30  # giorni tra la spesa pagata e il conteggio che la rimborsa


def leggi(v) -> list:
    """Il campo «rimborso» di una scheda: un oggetto, o un elenco se un conteggio rimborsa più fatture con importi diversi."""
    cent = lambda x: int((Decimal(str(x)) * 100).quantize(Decimal(1), ROUND_HALF_UP))
    esito = []
    for x in v if isinstance(v, list) else [v] if v else []:
        try:
            n, spesa, fatture = cent(x["importo"]), x.get("spesa"), x.get("fatture") or []
            spesa = None if spesa is None else cent(spesa)
            if n <= 0 or not fatture and not spesa or spesa is not None and spesa <= 0 or not isinstance(fatture, list) or any(not re.fullmatch(r"DOC-\d{6,}", str(i)) for i in fatture):
                raise ValueError
        except (KeyError, TypeError, AttributeError, ArithmeticError, ValueError):
            raise Rifiutato(MESSAGGIO) from None
        esito.append({"cent": n, "fatture": list(dict.fromkeys(fatture))} | ({"spesa": spesa} if spesa else {}))
    return esito


def _movimento(c, conteggio, cent, valuta, presi):
    """La spesa pagata con carta o conto e senza documento, se è una sola con quell'importo."""
    if not acquisti.attivi(c) or not conteggio["data"]:
        return None
    x = [m for m in acquisti.righe(c, dove="m.importo_cent=? AND m.valuta=? AND m.esito IN ('acquisto','documento') AND julianday(?)-julianday(m.data) BETWEEN ? AND ?",
                                   val=(cent, valuta, conteggio["data"], -DOPO, PRIMA)) if m["id"] not in presi]
    if len(x) != 1:
        return None
    if x[0]["esito"] == "documento":  # intanto è arrivata la sua fattura
        return c.execute("SELECT * FROM documento WHERE id=?", (x[0]["documenti"][0],)).fetchone() if len(x[0]["documenti"]) == 1 else None
    return x[0]


def accredito(c, conteggio, importi):
    """Il rimborso è già tolto dalle spese da un accredito sulla carta o sul conto?"""
    return bool(conteggio["data"]) and any(
        acquisti._stesso(conteggio, m["titolo"].casefold()) for m in
        acquisti.righe(c, dove="m.esito='rimborso' AND m.importo_cent=? AND julianday(m.data)-julianday(?) BETWEEN -10 AND 60", val=(-sum(importi), conteggio["data"])))


def tutti(c) -> list:
    """[{conteggio, cent, valuta, parti: [(spesa, centesimi tolti)], perche}]. «perche» dice come mai non si toglie niente."""
    tolto, presi, esito = defaultdict(int), set(), []
    for k in c.execute("SELECT * FROM documento WHERE rimborsi<>'[]' AND stato IN ('archiviato','mancante') ORDER BY data, id").fetchall():
        voci, valuta = json.loads(k["rimborsi"]), k["valuta"] or "CHF"
        gia = acquisti.attivi(c) and accredito(c, k, [v["cent"] for v in voci])
        for v in voci:
            parti, perche = [], ""
            suoi = [d for i in v["fatture"] if (d := c.execute("SELECT * FROM documento WHERE id=?", (i,)).fetchone())]
            if not v["fatture"] and (m := _movimento(c, k, v["spesa"], valuta, presi)):
                suoi = [m]
                presi.add(m["id"])
            if gia:
                perche = "l'accredito diminuisce già le spese"
            elif not suoi or len(suoi) < len(v["fatture"]):
                perche = "la fattura rimborsata non è in archivio"
            elif any(costi.conta(d) != "si" or costi.rimborso(d) or costi.mio(d) <= 0 for d in suoi):
                perche = "la fattura rimborsata non è contata nelle spese"
            else:
                def pieno(d):
                    v_ = d["valuta"] or "CHF"
                    return costi.mio(d) if v_ == valuta else round(costi.mio(d) * acquisti.CAMBIO.get(v_, (0, 0))[1]) if valuta == "CHF" else 0
                pesi, resta = [pieno(d) for d in suoi], v["cent"]
                for n, d in enumerate(suoi):  # in proporzione alle fatture; l'ultima prende il resto dell'arrotondamento
                    quota = resta if n == len(suoi) - 1 else round(v["cent"] * pesi[n] / (sum(pesi) or 1))
                    resta -= quota
                    quota = max(0, min(quota, pesi[n] - tolto[d["id"]]))
                    if quota:
                        tolto[d["id"]] += quota
                        parti.append((d, quota))
                if not parti:
                    perche = "la fattura è già rimborsata per intero" if sum(pesi) else "il rimborso è in un'altra valuta"
            esito.append({"conteggio": k, "cent": v["cent"], "valuta": valuta, "parti": parti, "perche": perche})
    return esito


def righe(c, visibile=lambda d: True):
    """I rimborsi con la forma di una spesa negativa, accanto alla fattura: stesso giorno, stessa voce, stessa persona."""
    return [dict(d) | {"id": f"rimborso:{r['conteggio']['id']}:{d['id']}", "tipo": "Rimborso", "titolo": r["conteggio"]["titolo"], "importo_cent": -n, "valuta": r["valuta"], "stato": "archiviato", "costo": "si",
                       "quota_cent": None, "pagato_cent": None, "acquisti_cent": None, "fattura": None, "paga_altro": 0, "divisa": 0, "spese_cent": 0, "conteggio": r["conteggio"]["id"], "da_verificare": 0}
            for r in tutti(c) for d, n in r["parti"] if visibile(d) and visibile(r["conteggio"])]


def di(c, id_):
    """I rimborsi che riguardano questo documento o movimento, come fattura e come conteggio."""
    x = tutti(c)
    return {"ricevuti": [(r["conteggio"], n, r["valuta"]) for r in x for d, n in r["parti"] if d["id"] == id_], "dati": [r for r in x if r["conteggio"]["id"] == id_]}
