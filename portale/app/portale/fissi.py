"""Spese fisse e assicurazioni. Qwen4 crea le voci dai documenti e i movimenti delle carte le completano; ciò che il proprietario cambia a mano resta suo."""
import calendar
import json
import re
from datetime import date

from . import db, impostazioni, persone
from .archivio import Rifiutato

ASSICURAZIONI = ["Auto", "Moto", "Casa", "Mobilia domestica", "Responsabilità civile", "Cassa malati", "Assicurazione complementare",
                 "Protezione giuridica", "Viaggi", "Vita e infortuni", "Animali", "Altra assicurazione"]
COSTI = ["Telefono", "Internet e TV", "Streaming e software", "Energia e acqua", "Affitto", "Ipoteca", "Spese della PPP", "Leasing e prestiti",
         "Trasporti pubblici", "Sport e tempo libero", "Giornali e associazioni", "Tasse ricorrenti", "Altro costo fisso"]
TIPI = ASSICURAZIONI + COSTI
OGNI = {1: "al mese", 2: "ogni due mesi", 3: "ogni tre mesi", 6: "ogni sei mesi", 12: "all'anno"}
CAMPI = ("tipo", "nome", "fornitore", "persona", "importo_cent", "valuta", "ogni", "rinnovo", "preavviso", "polizza", "copertura", "franchigia_cent", "inizio", "fine", "sussidio_cent")
# Fatture che possono nascondere una spesa ricorrente. Polizze e contratti si leggono sempre.
DA_LEGGERE = """stato='archiviato' AND (tipo IN ('Polizza','Contratto') OR (tipo='Fattura' AND (area='Assicurazioni' OR categoria IN
  ('Energia e acqua','Ipoteca','Affitto','Proprietà e PPP','Tasse e contributi','Telefonia e abbonamenti','Trasporti pubblici','Prestiti','Fatture varie','Documenti e assicurazioni'))))
  AND area<>'Altre persone'"""
SERVIZI = {"Acqua potabile": r"\bacqua\b(?! calda)", "Rifiuti": r"\brifiut", "Canalizzazioni": r"\bcanalizzazion|\bfognatur|\bdepurazion|\bacque (?:luride|reflue)", "Arginatura": r"\barginatur",
           "Elettricità": r"\belettric", "Gas": r"\bgas\b", "Tassa sui cani": r"\bcan[ei]\b"}
SOCIETA = {"sa", "ag", "gmbh", "sagl", "srl", "spa", "ltd", "inc", "assicurazioni", "assicurazione", "versicherung", "versicherungen", "assurances", "the", "la", "die"}


def da_leggere(c):
    """Movimenti solo da conti e carte: in un prestito il versamento sembrerebbe una spesa e le rate un'entrata."""
    letto = "NOT EXISTS(SELECT 1 FROM impostazione WHERE chiave='fissi:'||documento.id)"
    nostro = persone.nostro(c)
    return {"documenti": [r["id"] for r in c.execute(f"SELECT * FROM documento WHERE {DA_LEGGERE} AND {letto} ORDER BY data") if not r["persone_mano"] or nostro(r)],
            "estratti": [r["id"] for r in c.execute(f"SELECT id FROM documento WHERE stato='archiviato' AND tipo IN ('Estratto conto','Fattura') AND area='Finanze' AND categoria='Conti e carte' AND {letto} ORDER BY data")]}


def centesimi(v):
    if v in (None, ""):
        return None
    try:
        n = round(float(re.sub(r"['’\s]", "", str(v)).replace(",", ".")) * 100)
    except (ValueError, OverflowError):
        raise Rifiutato("L'importo non è un numero. Scrivi per esempio 50.00") from None
    if not 0 <= n < 10**10:
        raise Rifiutato("L'importo non è valido")
    return n


def _data(v):
    if not v:
        return None
    try:
        return date.fromisoformat(v).isoformat()
    except (ValueError, TypeError):
        raise Rifiutato("La data non è valida") from None


def _testo(v, massimo=120):
    return " ".join(str(v or "").split())[:massimo]


def pulisci(v: dict) -> dict:
    if v.get("tipo") not in TIPI:
        raise Rifiutato("Scegli un tipo dall'elenco")
    try:
        ogni, preavviso = int(v.get("ogni") or 12), int(v["preavviso"]) if v.get("preavviso") not in (None, "") else None
    except (ValueError, TypeError):
        raise Rifiutato("Il periodo non è valido") from None
    if ogni not in OGNI or (preavviso is not None and not 0 <= preavviso <= 24):
        raise Rifiutato("Il periodo non è valido")
    valuta = _testo(v.get("valuta") or "CHF", 3).upper()
    if not re.fullmatch("[A-Z]{3}", valuta):
        raise Rifiutato("La valuta non è valida")
    return {"tipo": v["tipo"], "nome": (n := _testo(v.get("nome")) or v["tipo"])[:1].upper() + n[1:], "fornitore": _testo(v.get("fornitore")), "persona": _testo(v.get("persona"), 60),
            "importo_cent": centesimi(v.get("importo")), "valuta": valuta, "ogni": ogni, "rinnovo": _data(v.get("rinnovo")), "preavviso": preavviso,
            "polizza": _testo(v.get("polizza"), 60), "copertura": _testo(v.get("copertura"), 600), "franchigia_cent": centesimi(v.get("franchigia")), "inizio": _data(v.get("inizio")), "fine": _data(v.get("fine")),
            "sussidio_cent": centesimi(v.get("sussidio")) or None}


def chiave(nome):
    """La parola che identifica un'azienda: 'La Mobiliare Assicurazioni SA' -> 'mobiliare'."""
    parole = [p for p in re.findall(r"[^\W\d_]{2,}", (nome or "").casefold()) if p not in SOCIETA]
    return parole[0] if parole else ""


def _persona(c, nome):
    """'Rossi Mario' e 'Mario Rossi' sono la stessa persona: vale la forma già usata."""
    if (noto := persone.chi(nome, fam := persone.famiglia(c))) in {f["nome"] for f in fam}:
        return noto
    parole = sorted(nome.casefold().split())
    for r in c.execute("SELECT DISTINCT persona FROM fisso WHERE persona<>''"):
        if sorted(r["persona"].casefold().split()) == parole:
            return r["persona"]
    return nome


def _numero(p):
    return re.sub(r"\W", "", p or "").casefold()


def servizio(testo):
    """Che cosa si paga a un Comune o a un'azienda che manda fatture diverse. Vuoto se il testo non lo dice, o se ne nomina più di uno."""
    trovati = [k for k, m in SERVIZI.items() if re.search(m, testo, re.I)]
    if trovati == ["Acqua potabile"] and re.search(r"\bconsum", testo, re.I) and not re.search(r"\bbase\b", testo, re.I):
        return "Acqua potabile, consumo"
    return trovati[0] if len(trovati) == 1 else ""


def _uguale(c, v, usate=(), che=""):
    """La voce già presente a cui si riferisce questo documento, o None. «che» è il servizio: due servizi diversi dello stesso fornitore sono due spese."""
    stessi = [r for r in c.execute("SELECT * FROM fisso WHERE tipo=? ORDER BY id", (v["tipo"],))
              if (r["id"] not in usate or (r["nome"], r["importo_cent"]) == (v["nome"], v["importo_cent"])) and (v["tipo"] in ASSICURAZIONI or not che or servizio(r["nome"]) in ("", che))]
    if v["tipo"] == "Cassa malati" and v["persona"]:
        # Ognuno ha una sola assicurazione di base: un altro numero o un'altra cassa vuol dire che è cambiata.
        return next((r for r in stessi if r["persona"] == v["persona"]), None)
    persona = lambda r: v["persona"] == r["persona"] or not v["persona"] or not r["persona"]
    numero = _numero(v["polizza"])
    trovate = [r for r in stessi if numero and _numero(r["polizza"]) == numero and persona(r)]
    if not trovate:
        # Sulle bollette il numero cambia ogni volta: distingue solo le polizze.
        distinto = lambda r: v["tipo"] in ASSICURAZIONI and numero and _numero(r["polizza"])
        trovate = [r for r in stessi if chiave(v["fornitore"]) and chiave(r["fornitore"]) == chiave(v["fornitore"]) and persona(r) and not distinto(r)]
    return min(trovate, default=None, key=lambda r: (r["persona"] != v["persona"], r["nome"].casefold() != v["nome"].casefold(),
                                                     abs((r["importo_cent"] or 0) - (v["importo_cent"] or 0))))


def _dalla_carta(c, v, usate):
    """La stessa spesa già vista sulla carta. Chi paga può non essere chi usa il servizio, perciò la persona non conta."""
    k, anno = chiave(v["fornitore"]), annuo(v)
    if not k or not anno:
        return None
    return next((r for r in c.execute("SELECT * FROM fisso x WHERE origine='movimenti' AND NOT EXISTS (SELECT 1 FROM fisso_documento WHERE fisso=x.id) ORDER BY id")
                 if r["id"] not in usate and k in (chiave(r["fornitore"]), chiave(r["esercente"])) and annuo(r) and abs(annuo(r) - anno) <= anno * 0.05), None)


def aggiungi(c, v, origine="mano", **altro):
    if origine == "mano":
        v = pulisci(v)
        v["persona"] = _persona(c, v["persona"])
    k = v | {"origine": origine, "controllato": int(origine == "mano"), "creato": db.iso(), "modificato": db.iso(), **altro}
    return c.execute(f"INSERT INTO fisso({','.join(k)}) VALUES({','.join('?' * len(k))})", tuple(k.values())).lastrowid


def _vecchio(giorno):
    return bool(giorno) and (date.today() - date.fromisoformat(giorno)).days > 730


def dal_documento(c, d, voci):
    """Crea o aggiorna le voci lette in un documento. Quelle eliminate dal proprietario non tornano."""
    nuove = aggiornate = scartate = 0
    usate = set()  # due righe dello stesso documento sono due spese diverse
    for v in voci:
        try:
            v = pulisci(v)
        except Rifiutato:
            scartate += 1
            continue
        if v["tipo"] == "Cassa malati":  # per legge si disdice entro fine novembre per fine anno
            v |= {"rinnovo": f"{(d['data'] or db.iso())[:4]}-12-31", "preavviso": 1}
        v["persona"] = _persona(c, v["persona"])
        che = ""
        if v["tipo"] in COSTI:
            che = servizio(v["nome"])
            if len(voci) == 1 and che in ("", "Acqua potabile") and (nel_titolo := servizio(dict(d).get("titolo") or "")) and nel_titolo != che and (not che or nel_titolo.startswith(che)):
                che = v["nome"] = nel_titolo  # il nome deve dire la differenza: è così che si riconosce la prossima fattura
        r = _uguale(c, v, usate, che)
        if r is None and (r := _dalla_carta(c, v, usate)):
            _scrivi(c, r["id"], {"capito": 1})  # il documento dice già che cos'è
        if r is None:
            # Un documento di più di due anni fa, senza altri più recenti, racconta quasi sempre una spesa finita.
            n = aggiungi(c, v, "documento", stato="finito" if _vecchio(d["data"]) else "attivo")
            nuove += 1
            usate.add(n)
        else:
            n = r["id"]
            usate.add(n)
            if r["stato"] == "eliminato":
                continue
            ultimo = c.execute("SELECT max(data) FROM fisso_documento WHERE fisso=?", (n,)).fetchone()[0]
            toccati = set(json.loads(r["toccati"]))
            piu_recente = not ultimo or (d["data"] or "") >= ultimo
            cambi = {k: x for k, x in v.items() if x not in (None, "") and k not in toccati and x != r[k] and (piu_recente or r[k] in (None, ""))}
            if v["importo_cent"] is None or "importo_cent" in toccati:
                cambi.pop("ogni", None)  # importo e periodo vanno sempre insieme
            if not r["inizio"]:
                cambi.pop("inizio", None)  # vale già: un rinnovo non la fa ricominciare
            if "nome" in cambi and r["nome"] != r["tipo"]:
                del cambi["nome"]
            if piu_recente and r["stato"] == "finito" and not r["fine"] and "stato" not in toccati and not _vecchio(d["data"]):
                cambi["stato"] = "attivo"
            if r["controllato"] and {"rinnovo", "preavviso", "copertura", "franchigia_cent", "polizza", "fine"} & set(cambi):
                cambi["controllato"] = 0  # condizioni diverse da quelle già viste: si ricontrollano
            if cambi:
                _scrivi(c, n, cambi)
                aggiornate += 1
        c.execute("INSERT OR REPLACE INTO fisso_documento VALUES(?,?,?,?,?)", (n, d["id"], d["data"], v["importo_cent"], v["ogni"]))
    return {"nuove": nuove, "aggiornate": aggiornate, "scartate": scartate}


def _scrivi(c, n, cambi):
    k = cambi | {"modificato": db.iso()}
    c.execute(f"UPDATE fisso SET {','.join(x + '=?' for x in k)} WHERE id=?", (*k.values(), n))


def modifica(c, n, v):
    """Correzione del proprietario: i campi cambiati non vengono più toccati da Qwen4."""
    r, v = prendi(c, n), pulisci(v)
    v["persona"] = _persona(c, v["persona"])
    cambi = {k: x for k, x in v.items() if x != (r[k] if r[k] is not None or k not in ("fornitore", "persona", "polizza", "copertura") else "")}
    toccati = set(json.loads(r["toccati"])) | set(cambi)
    if toccati & {"importo_cent", "ogni"}:
        toccati |= {"importo_cent", "ogni"}
    _scrivi(c, n, cambi | {"toccati": json.dumps(sorted(toccati)), "controllato": 1})


def prendi(c, n):
    r = c.execute("SELECT * FROM fisso WHERE id=?", (n,)).fetchone()
    if not r:
        raise Rifiutato("Questa voce non esiste")
    return r


def stato(c, n, quale):
    r = prendi(c, n)
    _scrivi(c, n, ({"fine": None} if quale == "attivo" else {}) | {"stato": quale, "controllato": 1, "toccati": json.dumps(sorted({*json.loads(r["toccati"]), "stato"}))})


def chiudi_disdette(c, oggi=None):
    """Una voce disdetta resta attiva fino all'ultimo giorno, poi passa da sola tra quelle finite."""
    c.execute("UPDATE fisso SET stato='finito' WHERE stato='attivo' AND fine<?", ((oggi or date.today()).isoformat(),))


def futura(r, oggi=None):
    """Non è ancora cominciata: si vede, ma non entra nei totali."""
    return bool(r["inizio"]) and r["inizio"] > (oggi or date.today()).isoformat()


def netto(r):
    """Quanto si paga ogni volta, tolto il sussidio. Può scendere sotto zero: quello che avanza riduce le complementari sulla stessa fattura."""
    return None if r["importo_cent"] is None else r["importo_cent"] - ((r["sussidio_cent"] or 0) if "sussidio_cent" in r.keys() else 0)


def annuo(r):
    return None if r["importo_cent"] is None else round(netto(r) * 12 / r["ogni"])


def parti(c):
    """{voce: (la propria parte, l'importo intero, se è una stima)} per le spese divise con chi non è in famiglia, dal documento più recente che la dice.

    Vale il resoconto della casa, dove stanno le correzioni a mano, poi la quota scritta nel documento."""
    from . import casa, resoconto  # qui dentro: servono solo dove si sommano le spese fisse
    if not c.execute("SELECT 1 FROM documento WHERE quota_cent IS NOT NULL LIMIT 1").fetchone() and not c.execute("SELECT 1 FROM casa_voce LIMIT 1").fetchone():
        return {}
    voci, nuove, fuori, _ = resoconto.righe(c)
    note = {d["id"]: (v["mia"], v["importo"], False) for v, trovati in zip(voci, casa.documenti_di(c, voci).values()) for d in trovati
            if v["chi"] != "entrata" and v["mia"] is not None and v["mia"] + v["sua"] and d["importo_cent"] is not None and abs(d["importo_cent"] - casa.com_era(v)["importo"]) <= 5}
    note |= {v["documento"]: (v["mia"], v["importo"], v["stima"]) for v in (x | x["del_documento"] for x in nuove + fuori) if v["mia"] is not None}  # le correzioni fatte solo nel resoconto qui non contano
    esito, saltate = {}, set()
    for r in c.execute("""SELECT l.fisso, d.id, d.importo_cent, d.quota_cent FROM fisso_documento l JOIN documento d ON d.id=l.documento
                          WHERE d.importo_cent>0 AND l.importo_cent IS NOT NULL AND d.stato IN ('archiviato','mancante') ORDER BY l.data DESC, d.id DESC"""):
        if r["fisso"] in esito:
            continue
        x = note.get(r["id"]) or (None if r["quota_cent"] is None else (min(r["quota_cent"], r["importo_cent"]), r["importo_cent"], False))
        if x:
            esito[r["fisso"]] = (*x[:2], x[2] or r["fisso"] in saltate)
        else:
            saltate.add(r["fisso"])  # la fattura più nuova non è ancora divisa: vale la proporzione di quella prima
    return {k: x for k, x in esito.items() if x[0] != x[1]}


def mia(r, quote):
    """La propria parte di ogni pagamento, o tutto se la spesa non è divisa."""
    n, x = netto(r), quote.get(r["id"])
    return n if n is None or not x else round(n * x[0] / x[1])


def annuo_mio(r, quote):
    n, x = annuo(r), quote.get(r["id"])
    return n if n is None or not x else round(netto(r) * x[0] / x[1] * 12 / r["ogni"])


def continua(c, r):
    """Finisce, ma il giorno dopo la stessa assicurazione riparte con un altro prezzo: non è una disdetta."""
    return bool(r["fine"]) and c.execute("SELECT 1 FROM fisso WHERE stato='attivo' AND tipo=? AND persona=? AND fornitore=? AND inizio=date(?,'+1 day')", (r["tipo"], r["persona"], r["fornitore"], r["fine"])).fetchone() is not None


def storia(righe):
    """I prezzi nel tempo, dal più recente, con la differenza all'anno rispetto al prezzo prima."""
    esito, prima = [], None
    for r in reversed(righe):
        a = annuo(r)
        esito.append(dict(r) | {"differenza": None if a is None or prima is None else a - prima, "prima": prima})
        prima = prima if a is None else a
    return esito[::-1]


def _mesi(d, n):
    m = d.year * 12 + d.month - 1 + n
    a, m = divmod(m, 12)
    # Nel dubbio il giorno è quello prima: una disdetta in anticipo vale, una in ritardo no.
    return date(a, m + 1, min(d.day, calendar.monthrange(a, m + 1)[1]))


def prossimo(r, oggi=None):
    """(rinnovo, ultimo giorno per la disdetta). Una data passata si ripete ogni anno."""
    if not r["rinnovo"] or r["fine"]:  # già disdetta: non si rinnova più
        return None, None
    oggi, inizio, anni = oggi or date.today(), date.fromisoformat(r["rinnovo"]), 0
    if r["inizio"]:  # non si rinnova e non si disdice prima di cominciare
        oggi = max(oggi, date.fromisoformat(r["inizio"]))
    while _mesi(inizio, 12 * anni) < oggi:
        anni += 1
    g = _mesi(inizio, 12 * anni)
    if r["preavviso"] is None:
        return g, None
    while _mesi(g, -r["preavviso"]) < oggi:
        anni += 1
        g = _mesi(inizio, 12 * anni)
    return g, _mesi(g, -r["preavviso"])


def elenco(c, visibile=lambda r: True):
    """Le voci attive per persona, con i conti già fatti. Di una spesa divisa conta la propria parte; «intero» è tutta la fattura."""
    chiudi_disdette(c)
    gruppi, totali, disdette, anticipo = {}, {}, [], int(impostazioni.leggi(c, "anticipo"))
    quote = parti(c)
    for r in c.execute("SELECT * FROM fisso WHERE stato='attivo' ORDER BY persona='' , persona COLLATE NOCASE, nome COLLATE NOCASE"):
        if not visibile(r):
            continue
        v = dict(r) | {"annuo": annuo_mio(r, quote), "netto": mia(r, quote), "intero": netto(r), "parte": quote.get(r["id"]), "futura": futura(r), "continua": continua(c, r)}
        v["prossimo"], v["entro"] = prossimo(r)
        g = gruppi.setdefault(r["persona"], {"assicurazioni": [], "costi": [], "totali": {}})
        g["assicurazioni" if r["tipo"] in ASSICURAZIONI else "costi"].append(v)
        if v["annuo"] is not None and not v["futura"]:
            for t in (g["totali"], totali):
                t[r["valuta"]] = t.get(r["valuta"], 0) + v["annuo"]
        if v["entro"] and (v["entro"] - date.today()).days <= anticipo:
            disdette.append(v)
    return gruppi, totali, sorted(disdette, key=lambda v: v["entro"])


def testo_offerte(r):
    """Richiesta per cercare sul web un'offerta migliore, senza nome, fornitore, numero di polizza, targa o indirizzo."""
    via = [p for p in r["persona"].split() if len(p) > 2] + [p for p in re.findall(r"[^\W\d_]{4,}", r["fornitore"] or "")]
    copertura = r["copertura"] or ""
    for p in via:
        copertura = re.sub(rf"\b{re.escape(p)}\b", "…", copertura, flags=re.I)
    copertura = re.sub(r"\b[A-Z]{2}[ .·-]?\d{1,6}\b|\b\d{5,}\b|\b(?:via|viale|piazza|strada)\s+[^,;.]+", "…", copertura, flags=re.I)
    s = lambda x: f"{r['valuta']} {x / 100:.2f}"
    genere = "un'assicurazione" if r["tipo"] in ASSICURAZIONI else "un servizio"
    righe = [f"Cerca in Svizzera offerte più convenienti per {genere} di questo tipo: {r['tipo']}."]
    if r["importo_cent"] is not None:  # un'offerta si confronta sul premio pieno: il sussidio non dipende dalla cassa
        righe.append(f"Oggi costa {s(round(r['importo_cent'] * 12 / r['ogni']))} all'anno{', prima del sussidio' if r['sussidio_cent'] else ''}.")
    if r["franchigia_cent"] is not None:
        righe.append(f"Franchigia: {s(r['franchigia_cent'])}.")
    if copertura:
        righe.append(f"Prestazioni attuali: {copertura}")
    return "\n".join(righe + ["Confronta prezzo, prestazioni e durata minima, e indica la fonte e la data di ogni prezzo. Non chiedere preventivi e non inviare dati."])
