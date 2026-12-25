"""Statistiche dei costi. Importi in centesimi, valute mai sommate tra loro."""
import re
from collections import defaultdict
from datetime import date

from .archivio import Rifiutato
from .db import iso

SUBITO = {"Fattura", "Scontrino", "Ricevuta"}
RISPARMIO = ("Previdenza", "Terzo pilastro")  # soldi messi da parte, non consumati
VOCI = {"Terzo pilastro": "Risparmio, terzo pilastro"}  # il nome con cui una categoria compare nelle spese
DA_CONFERMARE = {"Conteggio prestazioni", "Richiamo", "Decisione"}


def mio(d):
    """Quanto pesa sui conti: la propria parte se la spesa è in comune, altrimenti tutto l'importo. Se la parte non si sa ancora, niente."""
    if senza_parte(d) or d["importo_cent"] is None:
        return 0
    if d["fattura"] and d["costo"] != "si":  # sollecito di una fattura che c'è: pesano solo le spese aggiunte
        return d["spese_cent"]
    if d["quota_cent"] is None and d["acquisti_cent"] is not None and d["costo"] != "si":  # fattura di una carta: solo gli acquisti senza una loro fattura
        return d["acquisti_cent"]
    if d["quota_cent"] is None:
        return d["importo_cent"] if d["pagato_cent"] is None else d["pagato_cent"]  # pagata una cifra diversa da quella scritta
    return min(d["quota_cent"], d["importo_cent"]) if d["importo_cent"] >= 0 else d["quota_cent"]


def senza_parte(d) -> bool:
    """La paga un altro, o è divisa con chi non è in famiglia, e la propria parte non è ancora scritta."""
    return bool(d["paga_altro"] or d["divisa"]) and d["quota_cent"] is None


def conta(d) -> str:
    """'si', 'no' oppure 'da_confermare'."""
    if d["importo_cent"] is None or d["stato"] not in ("archiviato", "mancante"):
        return "no"
    if d["acquisti_cent"] == 0 and not d["costo"]:
        return "no"
    if d["tipo"] == "Richiamo" and d["acquisti_cent"] is None and not d["costo"]:
        if d["fattura"]:
            return "si" if d["pagato_si"] and d["spese_cent"] else "no"
        if (d["pagato_si"] or d["saldato"] and not d["pagato_mano"]) and not d["fattura_forse"] and not senza_parte(d):  # manca la fattura, ma è pagato: è l'unica traccia della spesa
            return "si"
    if senza_parte(d) and d["costo"] != "no":
        return "da_confermare"
    if d["costo"]:
        return d["costo"]
    return "si" if d["tipo"] in SUBITO else "da_confermare" if d["tipo"] in DA_CONFERMARE else "no"


def scegli(c, id_, scelta):
    if scelta == "a_se":  # conta già: si ricorda solo che non va più confrontata
        c.execute("UPDATE documento SET a_se=? WHERE id=?", (iso(), id_))
        return
    if scelta not in ("si", "no", None):
        raise Rifiutato("Scelta non valida")
    c.execute("UPDATE documento SET costo=? WHERE id=?", (scelta, id_))


def spartisci(c, d, parte, paga_altro, chi=""):
    """La propria parte di una spesa in comune. Vuota vuol dire tutto l'importo, se nessun altro c'entra. «chi» è chi paga la fattura.

    Un pagamento diviso, scritto dal resoconto della casa, resta finché non cambia chi paga."""
    if parte is not None and (d["importo_cent"] is None or parte > d["importo_cent"]):
        raise Rifiutato(f"La tua parte non può superare l'importo del documento, {d['valuta'] or 'CHF'} {(d['importo_cent'] or 0) / 100:.2f}. Non ho salvato niente")
    c.execute("UPDATE documento SET quota_cent=?, paga_altro=?, paga_nome=?, altro_cent=?, quota_mano=1 WHERE id=?", (parte, int(paga_altro), chi if paga_altro else "", d["altro_cent"] if bool(d["paga_altro"]) == bool(paga_altro) else None, d["id"]))


def scegli_tipo(c, tipo, scelta, visibile=lambda d: True):
    """Una decisione per tutti i documenti di quel tipo ancora da confermare."""
    if scelta not in ("si", "no"):
        raise Rifiutato("Scelta non valida")
    ids = [d["id"] for d in righe(c, visibile) if d["tipo"] == tipo != "Richiamo" and conta(d) == "da_confermare" and not senza_parte(d)]
    c.executemany("UPDATE documento SET costo=? WHERE id=?", [(scelta, i) for i in ids])
    return len(ids)


def anno(d, riferimento=False):
    if riferimento and d["anno_riferimento"]:
        return d["anno_riferimento"]
    return int(d["data"][:4]) if d["data"] else None


def righe(c, visibile=lambda d: True):
    return [d for d in c.execute("SELECT * FROM documento WHERE importo_cent IS NOT NULL ORDER BY data") if visibile(d)]


def risparmio(docs):
    """Quanto di queste spese è risparmio per la pensione."""
    return sum(mio(d) for d in docs if (d["area"], d["categoria"]) == RISPARMIO)


def rimborso(d):
    return d["tipo"] == "Conteggio prestazioni"


def anni(docs, riferimento=False):
    return sorted({a for d in docs if conta(d) == "si" and (a := anno(d, riferimento))}, reverse=True)


def gruppi(d):
    """(categoria, mittente) sotto cui questa spesa finisce nelle barre."""
    return f"{d['area'] or 'Senza area'} / {VOCI.get(d['categoria']) or d['categoria'] or 'Altro'}", d["mittente"] or "Senza mittente"


def di_voce(docs, categoria="", mittente=""):
    """Le spese che formano una barra. I rimborsi restano fuori, come nei totali."""
    return [d for d in docs if not rimborso(d) and (not categoria or gruppi(d)[0] == categoria) and (not mittente or gruppi(d)[1] == mittente)]


def del_mese(docs, mese, riferimento=False):
    """I documenti che nel grafico stanno nella colonna di quel mese, di ogni anno."""
    return [d for d in docs if d["data"] and int(d["data"][5:7]) == mese and int(d["data"][:4]) == anno(d, riferimento)]


def vuoto():
    return {"totale": 0, "precedente": 0, "precedente_finora": 0, "rimborsi": 0, "mesi": [0] * 12, "mesi_prima": [0] * 12, "senza_mese": 0,
            "aree": defaultdict(int), "categorie": defaultdict(int), "mittenti": defaultdict(int), "documenti": [], "rimborsati": []}


def totali(docs, quale, riferimento=False, oggi=None):
    """{valuta: {totale, precedente, precedente_finora, rimborsi, mesi[12], mesi_prima[12], aree{}, categorie{}, mittenti{}, documenti[]}}"""
    esito, giorno = defaultdict(vuoto), (oggi or date.today()).isoformat()[4:]
    for d in docs:
        a = anno(d, riferimento)
        if conta(d) != "si" or a not in (quale, None if quale is None else quale - 1):
            continue
        t, n = esito[d["valuta"] or "CHF"], mio(d)
        if rimborso(d):
            if a == quale:
                t["rimborsi"] += n
                t["rimborsati"].append(d)
                t["documenti"].append(d)
            continue
        if a != quale:
            t["precedente"] += n
            if d["data"] and int(d["data"][:4]) == a:
                t["mesi_prima"][int(d["data"][5:7]) - 1] += n
                t["precedente_finora"] += n if d["data"][4:] <= giorno else 0
            continue
        t["totale"] += n
        t["documenti"].append(d)
        if d["data"] and int(d["data"][:4]) == a:
            t["mesi"][int(d["data"][5:7]) - 1] += n
        else:
            t["senza_mese"] += n
        t["aree"][d["area"] or "Senza area"] += n
        categoria, mittente = gruppi(d)
        t["categorie"][categoria] += n
        t["mittenti"][mittente] += n
    return dict(esito)


MESI = "gennaio febbraio marzo aprile maggio giugno luglio agosto settembre ottobre novembre dicembre".split()


def periodo(d):
    """I mesi scritti nel titolo, con l'anno se c'è: «Premio, agosto 2026»."""
    return set(re.findall(rf"\b({'|'.join(MESI)})\b(?:\s+(\d{{4}}))?", (d["titolo"] or "").casefold()))


def altra_rata(a, b):
    """Un premio che torna ogni mese: stesso tipo di documento, mesi diversi nel titolo. Tra una fattura e la sua ricevuta il mese può cambiare, quindi il dubbio resta."""
    pa, pb = periodo(a), periodo(b)
    return a["tipo"] == b["tipo"] and bool(pa and pb) and not pa & pb


NUMERI = re.compile(r"(?<![\d.,'’])\d{5,}(?![\d'’]|[.,]\d)")
GIORNI_SCRITTI = re.compile(r"\b(\d{1,2})\.(\d{1,2})\.(\d{4})\b")
SUO_NUMERO = re.compile(r"^\W*(?:fattura|multa|ordine|ricevuta|scontrino)\b[^.,;:\d]{0,40}?(\d{5,})", re.I)


def si_distinguono(a, b):
    """Due documenti dello stesso tipo con date o numeri diversi sono due spese. Tra una fattura e la sua ricevuta i numeri cambiano, quindi il dubbio resta."""
    if a["tipo"] != b["tipo"]:
        return False
    date_, numeri = (lambda d: set(GIORNI_SCRITTI.findall(d["titolo"] or ""))), (lambda d: set(NUMERI.findall(d["titolo"] or "")))
    suo = lambda d: set(SUO_NUMERO.findall(d["riassunto"] or ""))
    return any(x and y and not x & y for x, y in ((f(a), f(b)) for f in (date_, numeri, suo)))


def _a_se(a, b):
    """L'utente ha detto che «a» è una spesa a sé, quando «b» era già in archivio. Un documento arrivato dopo si confronta di nuovo."""
    return bool(a["a_se"]) and a["a_se"] >= (b["aggiunto"] or "")


def doppioni(docs):
    """Gruppi di spese che contano tutte e forse sono la stessa: stesso mittente e importo, a non più di 45 giorni. Chi non ha niente da confrontare non c'è."""
    gruppi_ = defaultdict(list)
    for d in docs:
        if conta(d) == "si" and not rimborso(d) and d["mittente"] and d["data"]:
            gruppi_[(d["mittente"].casefold(), d["importo_cent"], d["valuta"])].append(d)
    def dubbio(a, b):
        return (a["animali"] == b["animali"] and not altra_rata(a, b) and not si_distinguono(a, b) and abs((date.fromisoformat(b["data"]) - date.fromisoformat(a["data"])).days) <= 45
                and not (a["costo"] and b["costo"]) and not _a_se(a, b) and not _a_se(b, a))
    esito = []
    for g in gruppi_.values():
        while g:
            insieme = [g.pop(0)]
            for x in insieme:  # cresce mentre si scorre: entrano anche quelli che somigliano ai somiglianti
                vicini = [y for y in g if dubbio(x, y)]
                insieme += vicini
                g = [y for y in g if y not in vicini]
            if len(insieme) > 1:
                esito.append(sorted(insieme, key=lambda d: (d["data"], d["id"])))
    return esito
