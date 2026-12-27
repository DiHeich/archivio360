"""Più voci scelte insieme: una risposta per tutte, o le stesse modifiche per tutte.

Ogni voce ha un genere: «m:12» un movimento, «s:ordini:7770:CHF» una serie di ordini permanenti uguali, «d:DOC-000001» un documento,
«c:DOC-000002» un possibile doppione, «f:3» una spesa fissa. Prima si controlla tutto, poi si scrive: una voce sbagliata non lascia le altre a metà."""
import json
import re
from collections import Counter, namedtuple
from datetime import date, datetime, timedelta

from . import acquisti, costi, db, fissi, imposte, panoramica, persone
from .archivio import AREE, Archivio, Rifiutato
from .paperless import ErrorePaperless

MASSIMO = 300
VOCE = re.compile(r"m:\d{1,12}|s:ordini:-?\d{1,12}:[A-Z]{3}|[cd]:[A-Z]{3}-[\w-]{1,40}|f:\d{1,12}")
Scelti = namedtuple("Scelti", "movimenti documenti coppie fissi")
RISPOSTE = {"conta": "contano nelle spese", "no": "non contano", "portale": "decide il portale", "proposti": "contano i documenti proposti"}
CORTI = {"titolo": "il titolo", "mittente": "il mittente"}


def leggi(c, voci):
    """Le righe scelte, senza ripetizioni. Se una non c'è più, niente vale: la pagina era vecchia."""
    voci = list(dict.fromkeys(voci))
    if not voci:
        raise Rifiutato("Metti prima la spunta su una o più voci")
    if any(not VOCE.fullmatch(v) for v in voci):
        raise Rifiutato("Una delle voci scelte non è valida. Non ho salvato niente")
    serie = {v[2:] for v in voci if v[0] == "s"}
    if serie:
        uguali = [(f"ordini:{m['importo_cent']}:{m['valuta']}", m["movimento"]) for g in acquisti.gruppi(c) if g["chiave"] == "ordini" for m in g["righe"]]
        if serie - {k for k, _ in uguali}:
            raise Rifiutato("A una di queste domande hai già risposto: ricarica la pagina. Non ho salvato niente")
        voci = list(dict.fromkeys([v for v in voci if v[0] != "s"] + [f"m:{n}" for k, n in uguali if k in serie]))
    if len(voci) > MASSIMO:
        raise Rifiutato(f"Sono {len(voci)} voci: se ne possono scegliere {MASSIMO} alla volta. Non ho salvato niente")

    def prendi(genere, tabella):
        righe = [c.execute(f"SELECT * FROM {tabella} WHERE id=?", (v[2:],)).fetchone() for v in voci if v[0] == genere]
        if None in righe:
            raise Rifiutato("Una delle voci scelte non c'è più: ricarica la pagina. Non ho salvato niente")
        return righe
    return Scelti(prendi("m", "movimento"), prendi("d", "documento"), prendi("c", "documento"), prendi("f", "fisso"))


def quante(n, una, tante):
    return f"{n} {una if n == 1 else tante}"


# ---------- risposte sulle spese ----------
def rispondi(c, s, scelta):
    """Una risposta per movimenti e documenti insieme. Restituisce che cosa dire all'utente."""
    if scelta not in RISPOSTE:
        raise Rifiutato("Scelta non valida")
    mm = [m for m in s.movimenti if scelta != "proposti" or len(json.loads(m["documenti"])) == 1]
    dd = [d for d in s.documenti if d["importo_cent"] is not None and d["stato"] in ("archiviato", "mancante")] if scelta != "proposti" else []
    restano = sum(map(len, s)) - len(mm) - len(dd)
    if not mm and not dd:
        raise Rifiutato("Nessuna di queste voci ha un documento proposto. Scegli «Abbina a un documento»" if scelta == "proposti" else "Questa risposta non vale per le voci scelte")
    costo = {"conta": "si", "no": "no", "portale": None}
    _scrivi(c, {m["id"]: json.loads(m["documenti"])[0] if scelta == "proposti" else None if scelta == "portale" else scelta for m in mm},
            {d["id"]: costo[scelta] for d in dd}, RISPOSTE[scelta])
    detto = f"Risposta salvata per {quante(len(mm) + len(dd), 'voce', 'voci')}."
    manca = sum(costi.conta(c.execute("SELECT * FROM documento WHERE id=?", (d["id"],)).fetchone()) == "da_confermare" for d in dd) if scelta == "conta" else 0
    if manca:
        detto += f" {'Un documento non conta' if manca == 1 else f'{manca} documenti non contano'} ancora: manca la tua parte."
    if restano:
        detto += " Una voce resta com'era: questa risposta lì non vale." if restano == 1 else f" {restano} voci restano com'erano: questa risposta lì non vale."
    return detto


def abbina(c, s, documento):
    """Tutti i movimenti scelti pagano questo documento, qualunque sia: conta lui e loro no."""
    d = c.execute("SELECT * FROM documento WHERE id=?", (documento,)).fetchone()
    if not s.movimenti:
        raise Rifiutato("Scegli almeno un movimento")
    if not d or d["stato"] not in ("archiviato", "mancante"):
        raise Rifiutato("Questo documento non è in archivio")
    _scrivi(c, {m["id"]: d["id"] for m in s.movimenti}, {}, "abbinati a un documento")
    return f"{'Movimento abbinato' if len(s.movimenti) == 1 else f'{len(s.movimenti)} movimenti abbinati'} a «{d['titolo']}». Nelle spese vale il documento."


def _scrivi(c, movimenti, documenti, testo):
    """Scrive le risposte in una volta sola e ricorda quelle di prima, per poterle annullare."""
    prima = {"m": {n: [c.execute("SELECT scelta FROM movimento WHERE id=?", (n,)).fetchone()[0], v] for n, v in movimenti.items()},
             "d": {n: [c.execute("SELECT costo FROM documento WHERE id=?", (n,)).fetchone()[0], v] for n, v in documenti.items()}}
    with db.transazione(c):
        c.executemany("UPDATE movimento SET scelta=? WHERE id=?", [(v, n) for n, v in movimenti.items()])
        c.executemany("UPDATE documento SET costo=? WHERE id=?", [(v, n) for n, v in documenti.items()])
        acquisti.collega(c)
        db.scrivi_impostazione(c, "ultima_risposta", json.dumps(prima | {"quando": db.iso(), "testo": testo}))
        db.annota(c, db.TU, f"risposta insieme per {quante(len(movimenti) + len(documenti), 'voce', 'voci')}: {testo}")


def annullabile(c):
    """L'ultima risposta data a più voci, per un'ora: {quante, testo}."""
    x = json.loads(db.leggi_impostazione(c, "ultima_risposta", "null"))
    if x and db.adesso() - datetime.fromisoformat(x["quando"]) < timedelta(hours=1):
        return {"quante": len(x["m"]) + len(x["d"]), "testo": x["testo"]}


def annulla(c):
    """Rimette le risposte di prima. Una voce cambiata nel frattempo resta com'è."""
    if not annullabile(c):
        raise Rifiutato("Non c'è più niente da annullare")
    x, n = json.loads(db.leggi_impostazione(c, "ultima_risposta")), 0
    with db.transazione(c):
        for tabella, campo, voci in (("movimento", "scelta", x["m"]), ("documento", "costo", x["d"])):
            for id_, (prima, dopo) in voci.items():
                n += c.execute(f"UPDATE {tabella} SET {campo}=? WHERE id=? AND {campo} IS ?", (prima, id_, dopo)).rowcount
        acquisti.collega(c)
        c.execute("DELETE FROM impostazione WHERE chiave='ultima_risposta'")
        db.annota(c, db.TU, f"annullata una risposta per {quante(n, 'voce', 'voci')}")
    return f"Annullato: {quante(n, 'voce è', 'voci sono')} di nuovo com'{'era' if n == 1 else 'erano'}."


def vicini(c, movimenti, righe, quanti=30):
    """I documenti che più probabilmente sono stati pagati da questi movimenti: prima l'importo uguale, poi il più simile, poi la data."""
    somma, importi, giorni = sum(m["importo_cent"] for m in movimenti), [m["importo_cent"] for m in movimenti], [date.fromisoformat(m["data"]) for m in movimenti]

    def distanza(d):
        scarto = min(abs(d["importo_cent"] - abs(x)) for x in (somma, *importi))
        quando = min(abs((date.fromisoformat(d["data"]) - g).days) for g in giorni) if d["data"] else 9999
        return scarto > 0, scarto / max(1, abs(somma)) > 0.05 or quando > 120, scarto > abs(somma) // 20, quando, d["id"]
    return sorted((d for d in righe if d["importo_cent"]), key=distanza)[:quanti]


# ---------- spese fisse, documenti da verificare e doppioni ----------
def spese_fisse(c, s, giuste):
    voci = [f for f in s.fissi if f["stato"] == "attivo" and (not giuste or f["importo_cent"] is not None)]
    if not voci:
        raise Rifiutato("Manca l'importo: apri la spesa e scrivilo" if s.fissi and giuste else "Scegli almeno una spesa fissa")
    with db.transazione(c):
        for f in voci:
            if giuste:
                c.execute("UPDATE fisso SET controllato=1 WHERE id=?", (f["id"],))
            else:
                fissi.stato(c, f["id"], "finito")
        db.annota(c, db.TU, f"{quante(len(voci), 'spesa fissa segnata', 'spese fisse segnate')} come {'giuste' if giuste else 'non più attive'}")
    manca = len(s.fissi) - len(voci)
    return f"{quante(len(voci), 'spesa fissa segnata', 'spese fisse segnate')} come {('giusta' if len(voci) == 1 else 'giuste') if giuste else 'non più attiv' + ('a' if len(voci) == 1 else 'e')}." + (
        f" {'Una non ha' if manca == 1 else f'{manca} non hanno'} l'importo: va scritto prima." if manca and giuste else "")


def _uno_per_uno(a, righe, fai, fatto):
    """Paperless accetta un documento alla volta: chi non riesce resta com'era e si dice quale."""
    male, bene = [], 0
    a.rimanda = True
    try:
        for d in righe:
            try:
                fai(d)
                bene += 1
            except (Rifiutato, ErrorePaperless) as e:
                male.append(f"«{d['titolo']}»: {e}")
    finally:
        a.rifai()
    return " ".join([f"{fatto(bene)}." if bene else "", *([f"Non riusciti: {'; '.join(male[:5])}{f' e altri {len(male) - 5}' if len(male) > 5 else ''}."] if male else [])]).strip()


AZIONI = {"verificati": ("documenti", "verificato", "confermato come giusto", "documento segnato come verificato", "documenti segnati come verificati"),
          "ripristina": ("documenti", "ripristina", "ripristinato dal cestino", "documento ripristinato", "documenti ripristinati"),
          "cestino": ("documenti", "cestina", "spostato nel cestino", "documento spostato nel cestino", "documenti spostati nel cestino"),
          "stesso": ("coppie", "cestina", "doppione spostato nel cestino", "doppione spostato nel cestino", "doppioni spostati nel cestino"),
          "diverso": ("coppie", "diverso", "confermato che non è un doppione", "coppia tenuta com'è", "coppie tenute com'erano")}


def archivia(c, pl, s, azione):
    quali, metodo, nota, uno, tanti = AZIONI[azione]
    righe, a = getattr(s, quali), Archivio(c, pl)
    if azione == "stesso":  # la domanda può avere già avuto risposta in un'altra scheda
        aperti = {d["id"] for d in c.execute(panoramica.DOPPI)}
        if any(d["id"] not in aperti for d in righe):
            raise Rifiutato("A una di queste domande hai già risposto: ricarica la pagina. Non ho salvato niente")
    if not righe:
        raise Rifiutato("Questa risposta non vale per le voci scelte")

    def fai(d):
        getattr(a, metodo)(d["id"])
        db.annota(c, db.TU, nota, d["id"])
    return _uno_per_uno(a, righe, fai, lambda n: quante(n, uno, tanti))


# ---------- modifiche ----------
def _giorno(v, nome):
    if not v:
        return None
    try:
        g = date.fromisoformat(v)
    except ValueError:
        raise Rifiutato(f"{nome} non è una data valida. Non ho salvato niente") from None
    if not 1900 <= g.year <= 2100:
        raise Rifiutato(f"{nome} non è una data valida. Non ho salvato niente")
    return g.isoformat()


def _propri(d, f):
    """I campi scritti accanto a un documento. Conta solo quello che l'utente ha cambiato rispetto a come lo vedeva."""
    nuovi = {}
    for k in ("titolo", "mittente", "data", "importo", "scadenza"):
        v = f.get(f"{k}:{d['id']}")
        if v is None or v.strip() == (f.get(f"era_{k}:{d['id']}") or "").strip():
            continue
        v = v.strip()
        if k in CORTI:
            if len(v) > 128 or k == "titolo" and not v:
                raise Rifiutato(f"Controlla {CORTI[k]} di «{d['titolo']}»: serve un testo di al massimo 128 lettere. Non ho salvato niente")
            nuovi[k] = v or None
        elif k == "importo":
            nuovi["importo_cent"] = fissi.centesimi(v)
            if v and not d["valuta"]:
                nuovi["valuta"] = "CHF"
        else:
            nuovi[k] = _giorno(v, f"«{v}»")
    return nuovi


def modifica(c, pl, s, f, nomi=(), bestie=()):
    """Applica ai documenti scelti i campi riempiti, e solo quelli. «f» è il modulo."""
    dd = s.documenti
    if not dd:
        raise Rifiutato("Scegli almeno un documento")
    if any(d["stato"] not in ("archiviato", "mancante") for d in dd):
        raise Rifiutato("Uno dei documenti non è ancora archiviato, o è nel cestino. Non ho salvato niente")
    propri = {d["id"]: _propri(d, f) for d in dd}
    if m := (f.get("mittente") or "").strip():
        if len(m) > 128:
            raise Rifiutato("Il mittente è troppo lungo. Non ho salvato niente")
        for k in propri.values():
            k["mittente"] = m
    area, _, categoria = (f.get("collocazione") or "").partition("|")
    if area and categoria not in AREE.get(area, []):
        raise Rifiutato("Area o categoria sconosciuta")
    costo, pagato, fiscale = f.get("costo") or "", f.get("pagato") or "", f.get("fiscale") or ""
    if costo not in ("", "si", "no", "portale") or pagato not in ("", "si", "senza", "no") or fiscale not in ("", "si", "no"):
        raise Rifiutato("Scelta non valida")
    if pagato == "si" and not f.get("quando"):
        raise Rifiutato("Scrivi quando sono state pagate, oppure scegli «Pagate, senza data». Non ho salvato niente")
    giorno = panoramica.giorno_pagamento(f["quando"]) if pagato == "si" else None
    da_pagare = [d for d in dd if d["tipo"] in panoramica.DA_PAGARE] if pagato else []
    gente = f.get("cambia_persone") == "si"
    if not (area or costo or pagato or fiscale or gente or f.get("verificati") or any(propri.values())):
        raise Rifiutato("Non hai cambiato niente: riempi almeno un campo")
    # Prima quello che sta solo nel portale, tutto insieme: se un valore non va bene non resta niente a metà.
    with db.transazione(c):
        for d in dd:
            if gente:
                persone.correggi(c, d["id"], nomi, bestie, f.get("nuovo") or "")
            if costo and d["importo_cent"] is not None:
                costi.scegli(c, d["id"], None if costo == "portale" else costo)
            if fiscale:
                imposte.scegli(c, d["id"], fiscale == "si", f.get("anno"), f.get("voce") or None)
        for d in da_pagare:
            panoramica.segna_pagato(c, d, pagato, giorno)
        if costo or pagato or gente:
            acquisti.collega(c)
    a = Archivio(c, pl)

    def fai(d):
        if propri[d["id"]]:
            a.cambia(d["id"], **propri[d["id"]])
        if area and (d["area"], d["categoria"]) != (area, categoria):
            a.sposta(d["id"], area, categoria)
        if f.get("verificati") and d["stato"] == "archiviato" and d["da_verificare"]:
            a.verificato(d["id"])
        db.annota(c, db.TU, "modificato insieme ad altri" if len(dd) > 1 else "modificato", d["id"])
    detto = _uno_per_uno(a, dd, fai, lambda n: quante(n, "documento modificato", "documenti modificati"))
    if pagato and len(da_pagare) < len(dd):
        detto += f" Il pagamento vale solo per fatture e solleciti: {quante(len(da_pagare), 'documento', 'documenti')}."
    if costo and (senza := sum(d["importo_cent"] is None for d in dd)):
        detto += f" {'Un documento non ha' if senza == 1 else f'{senza} documenti non hanno'} l'importo, quindi non cambia nelle spese."
    if area:
        detto += " Il PC sposta anche i file alla prossima sincronizzazione."
    return detto


def anno_di_molti(dd):
    """L'anno fiscale da proporre: quello più frequente tra i documenti scelti."""
    anni = Counter(d["anno_fiscale"] or d["anno_riferimento"] or (int(d["data"][:4]) if d["data"] else None) for d in dd)
    anni.pop(None, None)
    return anni.most_common(1)[0][0] if anni else date.today().year - 1
