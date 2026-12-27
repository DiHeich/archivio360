"""La situazione del proprietario in una pagina: che cosa fare, che cosa arriva, come va."""
import json
from datetime import date, timedelta

from . import acquisti, casa, corpo, costi, db, fissi, impostazioni, movimenti, persone, salute
from .archivio import Rifiutato

DA_PAGARE = ("Fattura", "Richiamo")


def _gruppi(c, d):
    """I pagamenti con lo stesso mittente e importo, in ordine di data: ognuno è una fattura con i suoi solleciti."""
    if d["tipo"] not in DA_PAGARE or not d["mittente"] or d["importo_cent"] is None or not d["data"]:
        return [[d]]
    uguali = c.execute("SELECT * FROM documento WHERE stato IN ('archiviato','mancante') AND tipo IN ('Fattura','Richiamo') AND data IS NOT NULL AND mittente=? COLLATE NOCASE AND importo_cent=? AND COALESCE(valuta,'CHF')=? ORDER BY data, tipo, id",
                       (d["mittente"], d["importo_cent"], d["valuta"] or "CHF")).fetchall()
    gruppi = []
    for x in uguali:
        if x["tipo"] == "Fattura" or not gruppi or (date.fromisoformat(x["data"]) - date.fromisoformat(gruppi[-1][0]["data"])).days > 180:
            gruppi.append([])
        gruppi[-1].append(x)
    return gruppi if any(x["id"] == d["id"] for x in uguali) else [[d]]


def stessa_fattura(c, d):
    """Gli altri documenti dello stesso pagamento: un sollecito appartiene alla fattura uguale che lo precede più da vicino."""
    uguali = next([x for x in g if x["id"] != d["id"]] for g in _gruppi(c, d) if any(x["id"] == d["id"] for x in g))
    capo = d["fattura"] or d["id"]  # i solleciti con le spese aggiunte hanno un importo diverso, ma un collegamento
    noti = {d["id"], *(x["id"] for x in uguali)}
    return uguali + [x for x in c.execute("SELECT * FROM documento WHERE stato IN ('archiviato','mancante') AND (id=?1 OR fattura=?1) ORDER BY data, id", (capo,)) if x["id"] not in noti]


def pagamento(c, d):
    """Il movimento che salda una fattura: stesso importo, stessa azienda, nei mesi giusti. Un movimento salda una fattura sola."""
    k = fissi.chiave(d["mittente"])
    if not k or d["importo_cent"] is None or not d["data"]:
        return None
    if sua := acquisti.di(c, d["id"]):  # anche un addebito solo che paga più fatture
        return sua[0]
    liberi = [m for m in c.execute("SELECT * FROM movimento WHERE scelta IS NULL AND importo_cent=? AND valuta=? ORDER BY data, id", (d["importo_cent"], d["valuta"] or "CHF")) if k in m["descrizione"].casefold()]
    if not liberi:
        return None
    for g in _gruppi(c, d):
        fine = max(_piu(x["scadenza"] or x["data"], 60) for x in g)
        segnata = next((x["pagato"] for x in g if x["pagato"] and x["pagato_si"]), None)  # un giorno solo programmato non dice ancora niente
        # Se la data del pagamento è già scritta, il suo movimento è quello di quei giorni.
        va = lambda m: abs((date.fromisoformat(m["data"]) - date.fromisoformat(segnata)).days) <= 7 if segnata else g[0]["data"] <= m["data"] <= fine
        trovato = next((m for m in liberi if va(m)), None)
        if any(x["id"] == d["id"] for x in g):
            return trovato
        if trovato:
            liberi.remove(trovato)
    return None


def _piu(giorno, giorni):
    try:
        return (date.fromisoformat(giorno) + timedelta(days=giorni)).isoformat()
    except OverflowError:
        return giorno


def giorno_pagamento(v):
    """La data del pagamento scritta dall'utente. Nel futuro è un pagamento programmato, al massimo fra due anni: più in là è di solito un errore."""
    try:
        g = date.fromisoformat(v)
    except ValueError:
        raise Rifiutato("La data del pagamento non è valida") from None
    if g > date.today() + timedelta(days=730):
        raise Rifiutato("La data del pagamento è troppo lontana: si può programmare fino a due anni da oggi")
    return g.isoformat()


def segna_pagato(c, d, scelta, giorno=None):
    """Segna una fattura, con la sua fattura e i solleciti collegati, come pagata («si», con il giorno), «senza» data o da pagare («no»). Restituisce gli altri documenti toccati."""
    dopo = scelta == "si" and giorno > date.today().isoformat()  # programmata: fino a quel giorno resta da pagare
    altri = [y for y in stessa_fattura(c, d) if scelta == "no" or y["importo_cent"] <= (d["importo_cent"] or 0)]  # pagata la fattura, le spese di un sollecito restano fuori
    for x in [d["id"], *(y["id"] for y in altri)]:
        c.execute("UPDATE documento SET pagato=?, pagato_si=?, pagato_mano=1 WHERE id=?", (giorno if scelta == "si" else None, int(scelta != "no" and not dopo), x))
    if scelta == "no":  # con il pagamento cade anche la cifra pagata, e la domanda torna
        c.execute("UPDATE documento SET pagato_cent=NULL, costo=NULL WHERE id=? AND pagato_cent IS NOT NULL", (d["id"],))
    return altri


def programmata(c, d):
    """Il giorno in cui questa fattura, o un suo sollecito, sarà pagata, se è programmato."""
    return next((x["pagato"] for x in (d, *stessa_fattura(c, d)) if x["pagato"] and not x["pagato_si"]), None)


def segna_arrivate(c):
    """Arrivato il giorno programmato, la fattura è pagata."""
    oggi = date.today().isoformat()
    if arrivate := [r[0] for r in c.execute("SELECT id FROM documento WHERE pagato_si=0 AND pagato<=?", (oggi,))]:
        with db.transazione(c):
            for id_ in arrivate:
                if c.execute("UPDATE documento SET pagato_si=1 WHERE id=? AND pagato_si=0 AND pagato<=?", (id_, oggi)).rowcount:
                    db.annota(c, "Portale", "pagata nel giorno programmato", id_)


def da_pagare(c, d):
    """Vero se questa fattura aspetta ancora il pagamento. Di una fattura con i solleciti vale solo l'ultimo che ha una scadenza."""
    if d["tipo"] not in DA_PAGARE:
        return False
    altri = stessa_fattura(c, d)
    return not (any(x["pagato_si"] or x["paga_altro"] for x in (d, *altri)) or any(pagamento(c, x) for x in (d, *altri))
                or any(x["scadenza"] and (x["data"] or "", x["id"]) > (d["data"] or "", d["id"]) for x in altri))



def agenda(c, oggi=None, giorni=None, indietro=30):
    """Pagamenti, scadenze e disdette in ordine di data. Le fatture già pagate non compaiono, quelle programmate stanno nel giorno del pagamento. Senza «giorni» vale l'anticipo scelto nelle impostazioni."""
    giorni = giorni or int(impostazioni.leggi(c, "anticipo"))
    oggi = oggi or date.today()
    da, a = (oggi - timedelta(days=indietro)).isoformat(), (oggi + timedelta(days=giorni)).isoformat()
    esito = []
    polizze = {r[0] for r in c.execute("SELECT documento FROM fisso_documento f JOIN fisso x ON x.id=f.fisso WHERE x.stato='attivo'")}
    for d in c.execute("SELECT * FROM documento WHERE stato IN ('archiviato','mancante') AND (tipo IN ('Fattura','Richiamo') AND pagato_si=0 AND pagato IS NOT NULL OR scadenza BETWEEN ? AND CASE WHEN categoria='Ipoteca' THEN ? ELSE ? END) ORDER BY scadenza", (da, (oggi + timedelta(days=max(giorni, int(impostazioni.leggi(c, "anticipo_ipoteca"))))).isoformat(), a)).fetchall():
        paga = d["tipo"] in DA_PAGARE
        if not da_pagare(c, d) if paga else d["pagato_si"] or d["id"] in polizze:
            continue
        if (il := programmata(c, d) if paga else None) and il > a:
            continue
        if not paga and d["scadenza"] < oggi.isoformat() and d["area"] not in ("Persona e famiglia", "Animali"):
            continue
        esito.append({"data": il or d["scadenza"], "genere": "Pagamento programmato" if il else "Da pagare" if paga else "Scade", "titolo": d["titolo"], "chi": d["mittente"], "dove": f"/documento/{d['id']}",
                      "importo": d["importo_cent"] if paga else None, "valuta": d["valuta"], "documento": d["id"] if paga else None, "persone": persone.di(d), "nomina": True,
                      "nota": f"La data viene dall'offerta{' del ' + d['data'][:4] if d['data'] else ''}: controllala sul contratto." if d["tipo"] == "Offerta" else "Il pagamento è dopo la scadenza." if il and d["scadenza"] and il > d["scadenza"] else "", "parte": costi.mio(d) if paga and d["quota_cent"] is not None else None})
    fissi.chiudi_disdette(c, oggi)
    quote = fissi.parti(c)
    for r in c.execute("SELECT * FROM fisso WHERE stato='attivo' AND (rinnovo IS NOT NULL OR fine IS NOT NULL)").fetchall():
        if fissi.continua(c, r):
            continue
        rinnovo, entro = fissi.prossimo(r, oggi)
        g = entro or rinnovo or date.fromisoformat(r["fine"])
        if g and g.isoformat() <= a:
            esito.append({"data": g.isoformat(), "genere": "Finisce, già disdetta" if r["fine"] else "Ultimo giorno per disdire" if entro else "Si rinnova", "titolo": r["nome"] if r["tipo"].casefold() in r["nome"].casefold() else f"{r['tipo']}, {r['nome']}", "chi": ", ".join(x for x in (r["fornitore"], r["persona"]) if x), "dove": f"/fissi/{r['id']}",
                          "importo": fissi.annuo_mio(r, quote), "valuta": r["valuta"], "documento": None, "persone": persone.di_fisso(r), "nomina": False})
    for r in c.execute("SELECT * FROM promemoria WHERE fatto IS NULL AND data<=?", (a,)):  # restano finché non sono fatti
        esito.append({"data": r["data"], "genere": "Promemoria", "titolo": r["testo"], "chi": "", "dove": "/scadenze", "importo": None, "valuta": None,
                      "documento": None, "persone": [], "nomina": False, "promemoria": r["id"]})
    for x in esito:
        x["mancano"] = (date.fromisoformat(x["data"]) - oggi).days
    return sorted(esito, key=lambda x: x["data"])


def ricorda(c, giorno, testo):
    testo = " ".join((testo or "").split())[:200]
    try:
        giorno = date.fromisoformat(giorno or "").isoformat()
    except ValueError:
        raise Rifiutato("Scegli la data del promemoria") from None
    if not testo:
        raise Rifiutato("Scrivi che cosa ricordare")
    if giorno < date.today().isoformat():
        raise Rifiutato("La data del promemoria è già passata")
    return c.execute("INSERT INTO promemoria(data,testo) VALUES(?,?)", (giorno, testo)).lastrowid


def in_ritardo(voci):
    """Quante fatture sono scadute e quanto fanno, valuta per valuta. I rinnovi non sono fatture."""
    tardi, somme = [x for x in voci if x["mancano"] < 0 and x["genere"] == "Da pagare"], {}
    for x in tardi:
        if x["importo"] is not None:
            v = x["valuta"] or "CHF"
            somme[v] = somme.get(v, 0) + x["importo"]
    return {"quante": len(tardi), "somme": somme}


DOPPI = """SELECT d.*, x.titolo AS altro_titolo, x.data AS altro_data, x.mittente AS altro_mittente, x.importo_cent AS altro_importo, x.valuta AS altro_valuta
           FROM documento d JOIN documento x ON x.id=d.doppione_di
           WHERE d.stato='archiviato' AND d.doppione_scelto=0 AND x.stato IN ('archiviato','mancante') ORDER BY d.id"""


def fallite(c):
    """Scansioni rimaste in errore sul PC che il proprietario non ha ancora visto."""
    viste = json.loads(db.leggi_impostazione(c, "fallite_viste", "[]"))
    return [f for f in json.loads(db.leggi_impostazione(c, "fallite", "[]")) if f["nome"] not in viste]


def da_controllare(c):
    """Tutto ciò che aspetta una decisione del proprietario: (chiavi, uno, tanti, dove). Le chiavi dicono al PC che cosa è nuovo."""
    q = lambda prima, sql: [f"{prima}:{r[0]}" for r in c.execute(sql)]
    doppi = [d["id"] for d in c.execute(DOPPI)]
    verifica = [i for i in q("verifica", "SELECT id FROM documento WHERE stato='archiviato' AND da_verificare=1 ORDER BY aggiunto DESC, id DESC") if i.split(":")[1] not in doppi]
    return [([f"doppio:{i}" for i in doppi], "possibile doppione", "possibili doppioni", "/controllare#doppi"),
            ([f"scansione:{f['nome']}" for f in fallite(c)], "scansione non riuscita", "scansioni non riuscite", "/controllare#fallite"),
            (q("errore", "SELECT id FROM documento WHERE stato='errore'"), "documento che il PC non è riuscito ad archiviare", "documenti che il PC non è riuscito ad archiviare", "/controllare#fallite"),
            (q("mancante", "SELECT id FROM documento WHERE stato='mancante'"), "documento sparito dal PC", "documenti spariti dal PC", "/documenti?solo=mancanti"),
            (verifica, "documento da verificare", "documenti da verificare", "/controllare#verificare"),
            (q("valore", "SELECT v.id FROM valore v JOIN documento d ON d.id=v.documento WHERE v.stato='proposto' AND d.stato IN ('archiviato','mancante')"), "valore medico da confermare", "valori medici da confermare", "/salute?sezione=confermare"),
            ([f"misure:{d['id']}" for d, numeri, _ in salute.scritte(c) if numeri], "documento con misure mediche da confermare", "documenti con misure mediche da confermare", "/salute?sezione=confermare"),
            (q("fisso", "SELECT id FROM fisso WHERE stato='attivo' AND controllato=0 ORDER BY persona, tipo, id"), "spesa fissa da controllare", "spese fisse da controllare", "/fissi"),
            ([f"costo:{d['id']}" for d in costi.righe(c, persone.nostro(c)) if costi.conta(d) == "da_confermare"], "importo da confermare nelle spese", "importi da confermare nelle spese", "/costi#confermare"),
            ([f"movimento:{m['id']}" for m in acquisti.dubbi(c)], "movimento da abbinare", "movimenti da abbinare", "/controllare#movimenti"),
            ([f"collegamento:{k}" + (f":{s}" if (s := corpo.collegamenti(c)[k]["scade"]) else "") for k in corpo.da_rinnovare(c)], "collegamento da autorizzare di nuovo", "collegamenti da autorizzare di nuovo", "/impostazioni#salute"),
            ([f"collegamento:{k}" for k in casa.da_rinnovare(c)], "collegamento della casa da autorizzare di nuovo", "collegamenti della casa da autorizzare di nuovo", "/impostazioni#collegamenti-casa")]


def in_attesa(c, id_):
    """I motivi per cui questa voce aspetta ancora in «Da controllare», per esempio {'verifica'}."""
    return {k.split(":", 1)[0] for kk, *_ in da_controllare(c) for k in kk if k.split(":", 1)[1] == str(id_)}


def prossima(c, generi):
    """La prossima voce dello stesso genere, da aprire senza ripassare dall'elenco."""
    for kk, *_ in da_controllare(c):
        for k in kk[:1]:
            genere, id_ = k.split(":", 1)
            if genere in generi and genere in ("verifica", "costo", "fisso", "errore"):
                r = c.execute("SELECT nome FROM fisso WHERE id=?" if genere == "fisso" else "SELECT titolo FROM documento WHERE id=?", (id_,)).fetchone()
                return {"dove": f"/fissi/{id_}" if genere == "fisso" else f"/documento/{id_}", "nome": r[0][:80]}


def da_sistemare(c):
    return [(len(k), uno if len(k) == 1 else tanti, dove) for k, uno, tanti, dove in da_controllare(c) if k]


def soldi(c, oggi=None):
    """Spese dell'anno fino a oggi, confrontate con lo stesso periodo dell'anno prima."""
    oggi = oggi or date.today()
    t = costi.totali(acquisti.spese(c, persone.nostro(c)), oggi.year, oggi=oggi).get("CHF")
    _, impegni, _ = fissi.elenco(c)
    return {"coperti": acquisti.mesi(acquisti.righe(c, persone.nostro(c)), oggi.year) if acquisti.attivi(c) else set(), "anno": oggi.year, "totale": t["totale"] if t else 0, "prima": t["precedente_finora"] if t else 0, "mesi": t["mesi"] if t else [0] * 12, "mesi_prima": t["mesi_prima"] if t else [0] * 12,
            "categorie": sorted(t["categorie"].items(), key=lambda x: -x[1])[:4] if t else [], "fissi": impegni.get("CHF", 0)}


def persone_salute(c, oggi=None):
    """Per ogni persona: esami fuori intervallo nell'ultima misura e ultima visita."""
    oggi, esito = oggi or date.today(), {}
    for persona, nome, unita, righe in salute.serie(c):
        u = salute.ultimo(righe)
        if salute.fuori(u):
            esito.setdefault(persona, {"fuori": [], "visita": None})["fuori"].append(u)
        else:
            esito.setdefault(persona, {"fuori": [], "visita": None})
    for d in c.execute("SELECT * FROM documento WHERE stato IN ('archiviato','mancante') AND area='Salute' AND categoria<>'Fatture mediche' AND data<=? ORDER BY data DESC", (oggi.isoformat(),)):
        p = esito.setdefault(salute.persona(d), {"fuori": [], "visita": None})
        p["visita"] = p["visita"] or d
    return dict(sorted(esito.items(), key=lambda x: (x[0] == "", x[0])))


def pratiche(c, oggi=None):
    """Documenti d'identità, contratti e ultime comunicazioni delle autorità."""
    oggi = oggi or date.today()
    q = lambda dove, n: c.execute(f"SELECT * FROM documento WHERE stato IN ('archiviato','mancante') AND {dove} ORDER BY data DESC LIMIT {n}").fetchall()
    identita = [dict(d) | {"scaduto": bool(d["scadenza"]) and d["scadenza"] < oggi.isoformat()} for d in q("categoria IN ('Documenti d''identità','Patente')", 8)]
    return {"identita": identita, "autorita": q("(area='Legale e autorità' OR (area='Imposte' AND categoria='Tassazioni e conguagli'))", 4)}
