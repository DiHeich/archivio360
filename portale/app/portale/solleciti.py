"""Un sollecito ripete una fattura. Se la fattura è in archivio, nelle spese conta quella; del sollecito contano solo le spese aggiunte, se sono state pagate.

Nel documento: «fattura» è quella collegata, «fattura_forse» quella da chiedere all'utente, «fattura_mano» dice che ha già risposto.
"""
import re
from datetime import date

from . import db, fissi, panoramica
from .archivio import Rifiutato

SPESE_MASSIME = 6000  # centesimi: oltre, non è più la stessa fattura con le spese di sollecito
GIORNI = 200
NUMERO = re.compile(r"fattur\w*[^.,;:]{0,25}?\b(?:[A-Z]{1,3} ?)?(\d{6,})", re.I)
SOSTITUISCE = re.compile(r"\bsostituisce DOC-\d{6}", re.I)  # lo scrive nel riassunto chi archivia
VISIBILI = "stato IN ('archiviato','mancante')"


def _testo(d):
    return f"{d['titolo'] or ''}. {d['riassunto'] or ''}"


def numeri(d):
    return set(NUMERO.findall(_testo(d)))


def _giorni(a, b):
    return (date.fromisoformat(b["data"]) - date.fromisoformat(a["data"])).days


def cerca(c, d):
    """(fattura, forse): quella sicura, oppure quella da chiedere. In mancanza della fattura, un secondo sollecito uguale si collega al primo."""
    if d["importo_cent"] is None or not d["mittente"]:
        return None, None
    suoi, k = numeri(d), fissi.chiave(d["mittente"])
    fatture = [x for x in c.execute(f"SELECT * FROM documento WHERE {VISIBILI} AND tipo='Fattura' AND importo_cent IS NOT NULL AND COALESCE(valuta,'CHF')=? AND id<>? ORDER BY id", (d["valuta"] or "CHF", d["id"]))
               if k and fissi.chiave(x["mittente"]) == k]
    if stesse := [x for x in fatture if any(n in re.sub(r"\D+", " ", _testo(x)).split() for n in suoi)]:
        return max(stesse, key=lambda x: x["importo_cent"]), None
    sostituiti = set(re.findall(r"DOC-\d{6}", d["riassunto"])) if SOSTITUISCE.search(d["riassunto"] or "") else set()
    if sostituiti and not sostituiti & {x["id"] for x in fatture}:  # prende il posto di fatture annullate: è l'unica traccia della spesa
        return None, None
    gruppo = next(g for g in panoramica._gruppi(c, d) if any(x["id"] == d["id"] for x in g))
    primo = gruppo[0]
    if primo["tipo"] == "Fattura":
        # Stesso importo, ma tutti e due hanno un numero ed è diverso: può essere la fattura di un altro mese.
        return (None, primo) if suoi and numeri(primo) else (primo, None)
    if d["data"]:
        vicine = [x for x in fatture if x["data"] and 0 <= _giorni(x, d) <= GIORNI and 0 <= d["importo_cent"] - x["importo_cent"] <= SPESE_MASSIME]
        if vicine:
            return None, min(vicine, key=lambda x: (d["importo_cent"] - x["importo_cent"], _giorni(x, d)))
    return (primo, None) if primo["id"] != d["id"] else (None, None)


def collega(c):
    """Ricalcola i collegamenti. Una risposta dell'utente resta, finché la fattura è in archivio."""
    with db.insieme(c):  # un documento che arriva a metà del conto cambierebbe l'elenco sotto i piedi
        _collega(c)


def _collega(c):
    ci_sono = {r["id"]: r["importo_cent"] for r in c.execute(f"SELECT id, importo_cent FROM documento WHERE {VISIBILI}")}
    for d in c.execute("SELECT * FROM documento WHERE tipo='Richiamo' OR fattura IS NOT NULL OR fattura_forse IS NOT NULL").fetchall():
        mano, sicura, forse = d["fattura_mano"], d["fattura"], None
        if d["tipo"] != "Richiamo" or (sicura and sicura not in ci_sono):
            mano, sicura = 0, None
        if d["tipo"] == "Richiamo" and d["id"] in ci_sono:
            if not mano:
                a, b = cerca(c, d)
                sicura, forse = a and a["id"], b and b["id"]
            elif not sicura:  # non è di quella fattura: potrebbe essere arrivata dopo quella giusta, ma solo con il numero uguale
                a, _ = cerca(c, d) if numeri(d) else (None, None)
                if a and numeri(d) & numeri(a):
                    sicura = a["id"]
        spese = max(0, (d["importo_cent"] or 0) - (ci_sono[sicura] or 0)) if sicura else 0
        nuovi = (mano, sicura, forse, spese)
        if nuovi != (d["fattura_mano"], d["fattura"], d["fattura_forse"], d["spese_cent"]):
            c.execute("UPDATE documento SET fattura_mano=?, fattura=?, fattura_forse=?, spese_cent=? WHERE id=?", (*nuovi, d["id"]))


def rispondi(c, d, scelta, quando="", cifra=""):
    """Le risposte alle domande su un sollecito: «stessa» o «altra» fattura; «pagato», «cifra» (un importo diverso) o «no» se la fattura non c'è."""
    if d["tipo"] != "Richiamo" or scelta not in ("stessa", "altra", "pagato", "cifra", "no"):
        raise Rifiutato("Scelta non valida")
    if scelta in ("stessa", "altra"):
        if not d["fattura_forse"]:
            raise Rifiutato("A questa domanda hai già risposto: ricarica la pagina")
        c.execute("UPDATE documento SET fattura=?, fattura_forse=NULL, fattura_mano=1 WHERE id=?", (d["fattura_forse"] if scelta == "stessa" else None, d["id"]))
        if scelta == "stessa" and d["costo"] == "si":  # la risposta più recente dice che la spesa è già quella della fattura
            c.execute("UPDATE documento SET costo=NULL WHERE id=?", (d["id"],))
        collega(c)
        return "Salvato. Conta la fattura, non il sollecito." if scelta == "stessa" else "Salvato. È il sollecito di un'altra fattura."
    if scelta == "no":
        c.execute("UPDATE documento SET costo='no' WHERE id=?", (d["id"],))
        return "Salvato. Questo sollecito non conta nelle spese."
    try:
        giorno = date.fromisoformat(quando).isoformat() if quando else d["pagato"]
    except ValueError:
        raise Rifiutato("La data del pagamento non è valida") from None
    if giorno and giorno > date.today().isoformat():
        raise Rifiutato("La data del pagamento è nel futuro")
    pagati = fissi.centesimi(cifra.strip())
    if pagati == 0 or (pagati is None and scelta == "cifra"):
        raise Rifiutato("Scrivi quanto hai pagato. Se non hai pagato niente, scegli «No»")
    if pagati == d["importo_cent"]:
        pagati = None
    c.execute("UPDATE documento SET costo='si', pagato=?, pagato_si=1, pagato_mano=1, pagato_cent=? WHERE id=?", (giorno, pagati, d["id"]))
    return "Salvato. Conta nelle spese " + ("con la cifra che hai pagato." if pagati else "ed è segnato come pagato.")


def contati_due_volte(docs, conta):
    """Solleciti che l'utente ha scelto di contare, anche se la loro fattura conta già."""
    contano = {d["id"] for d in docs if conta(d) == "si"}
    return [d for d in docs if d["fattura"] in contano and d["id"] in contano and d["costo"] == "si"]


def stati(c, conta):
    """Per ogni sollecito, che cosa si sa della sua fattura: {id: {stato, fattura}}. Stato: contata, non_contata, forse, ripete, manca."""
    tutti = c.execute(f"SELECT * FROM documento WHERE {VISIBILI} AND tipo='Richiamo'").fetchall()
    altri = {i for d in tutti for i in (d["fattura"], d["fattura_forse"]) if i}
    f = {r["id"]: r for r in c.execute(f"SELECT * FROM documento WHERE id IN ({','.join('?' * len(altri))})", tuple(altri))}
    def uno(d):
        x = f.get(d["fattura"] or d["fattura_forse"])
        if not x:
            return "manca"
        if not d["fattura"]:
            return "forse"
        return "ripete" if x["tipo"] != "Fattura" else "contata" if conta(x) == "si" else "non_contata"
    return {d["id"]: {"doc": d, "stato": uno(d), "fattura": f.get(d["fattura"] or d["fattura_forse"])} for d in tutti}


def di_fattura(c, d):
    """I solleciti di una fattura, in ordine di data."""
    return c.execute(f"SELECT * FROM documento WHERE {VISIBILI} AND fattura=? ORDER BY data, id", (d["id"],)).fetchall()
