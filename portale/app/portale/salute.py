"""Valori degli esami e letture dei documenti in attesa di conferma."""
import json
import math
import re
from collections import defaultdict
from datetime import date

from . import db
from .archivio import Rifiutato


def _numero(v, obbligatorio=False):
    if v in (None, "") and not obbligatorio:
        return None
    try:
        n = float(str(v).replace(",", "."))
    except ValueError:
        raise Rifiutato("Il valore non è un numero") from None
    if not math.isfinite(n):
        raise Rifiutato("Il valore non è un numero")
    return n


def pulisci(v: dict) -> dict:
    nome, unita = " ".join((v.get("nome") or "").split())[:80], (v.get("unita") or "").strip()[:30]
    if not nome:
        raise Rifiutato("Manca il nome dell'esame")
    try:
        giorno = date.fromisoformat(v.get("data") or "").isoformat()
    except ValueError:
        raise Rifiutato("La data non è valida") from None
    return {"nome": nome, "unita": unita, "data": giorno, "valore": _numero(v.get("valore"), True),
            "minimo": _numero(v.get("minimo")), "massimo": _numero(v.get("massimo")), "pagina": v.get("pagina")}


def da_leggere(c):
    return [r["id"] for r in c.execute("""SELECT id FROM documento d WHERE stato='archiviato' AND area='Salute' AND categoria='Esami di laboratorio'
                                          AND NOT EXISTS(SELECT 1 FROM impostazione WHERE chiave='esami:'||d.id)""")]


def proponi(c, documento, valori):
    n = 0
    for v in valori:
        v = pulisci(v)
        n += c.execute("""INSERT INTO valore(documento,data,nome,valore,unita,minimo,massimo,pagina) VALUES(?,?,?,?,?,?,?,?)
                          ON CONFLICT DO NOTHING""",
                       (documento, v["data"], v["nome"], v["valore"], v["unita"], v["minimo"], v["massimo"], v["pagina"])).rowcount
    return n


def conferma(c, id_, corretto: dict):
    v = pulisci(corretto)
    doppio = c.execute("""SELECT 1 FROM valore a JOIN valore b ON a.documento=b.documento WHERE b.id=? AND a.id<>b.id
                          AND a.data=? AND a.nome=? AND a.unita=?""", (id_, v["data"], v["nome"], v["unita"])).fetchone()
    if doppio:
        raise Rifiutato("Questo valore è già registrato per lo stesso documento")
    c.execute("""INSERT OR IGNORE INTO impostazione(chiave,valore)
                 SELECT 'unita_scheda:'||documento||':'||id, unita FROM valore
                 WHERE id=? AND unita<>? AND EXISTS(SELECT 1 FROM documento d WHERE d.id=valore.documento AND d.clinica<>'{}')""",
              (id_, v["unita"]))
    c.execute("UPDATE valore SET data=?,nome=?,valore=?,unita=?,minimo=?,massimo=?,stato='confermato',verificato='' WHERE id=?",
              (v["data"], v["nome"], v["valore"], v["unita"], v["minimo"], v["massimo"], id_))


def conferma_referto(c, documento):
    """Conferma i valori ancora proposti di un documento. Quelli doppi restano da guardare uno per uno."""
    n = 0
    for v in c.execute("SELECT * FROM valore WHERE documento=? AND stato='proposto'", (documento,)).fetchall():
        try:
            conferma(c, v["id"], dict(v))
            n += 1
        except Rifiutato:
            pass
    return n


def scarta(c, id_):
    c.execute("UPDATE valore SET stato='scartato' WHERE id=?", (id_,))


def _parole(t):
    return sorted(re.findall(r"\w+", t.casefold()))


def _stessa(m, v):
    """La misura scritta nella scheda è già questo valore? Il referto può chiamarla in modo un po' diverso: allora deve avere anche lo stesso numero."""
    a, b = _parole(m["nome"]), _parole(v["nome"])
    if isinstance(m["valore"], str) or m["data"] not in (None, v["data"]):
        return False
    ua, ub = m["unita"].casefold(), v["unita_scheda"].casefold()
    if ua != ub and (ua and ub or m["valore"] != v["valore"]):  # con lo stesso numero, chi ha saltato l'unità parla della stessa riga
        return False
    return b in (a, _parole(m.get("originale", ""))) or ((v["minimo"], v["massimo"]) != (None, None) and m["valore"] == v["valore"] and (set(a) <= set(b) or set(b) <= set(a)))


def _dubbi(m, dubbi):
    """I dubbi di lettura che nominano questa misura, nel suo giorno o senza dire quale."""
    if m.get("dubbio") or m.get("verificato"):
        return [m["dubbio"]] if m.get("dubbio") else []
    giorno = ".".join(reversed(m["data"].split("-"))) if m["data"] else ""
    return [t for t in dubbi if set(_parole(m["nome"])) <= set(_parole(t)) and (giorno in t or not re.search(r"\d\d\.\d\d\.\d{4}", t))]


def scritte(c, documento=None):
    """Le misure delle schede che nessuno ha ancora guardato: [(documento, [numeri], [risultati a parole])]. «n» è il posto nella scheda."""
    valori, esito, noti = defaultdict(list), [], {r[0] for r in c.execute("SELECT id FROM documento WHERE stato IN ('archiviato','mancante')")}
    for v in c.execute("""SELECT v.*, COALESCE(i.valore, v.unita) AS unita_scheda FROM valore v
                          LEFT JOIN impostazione i ON i.chiave='unita_scheda:'||v.documento||':'||v.id
                          WHERE (? IS NULL OR v.documento=?)""", (documento, documento)):
        valori[v["documento"]].append(v)
    annullate = {r[0].split(":", 1)[1] for r in c.execute("SELECT chiave FROM impostazione WHERE chiave LIKE 'verifica_annullata:%'")}
    for d in c.execute("SELECT * FROM documento WHERE stato IN ('archiviato','mancante') AND clinica<>'{}' AND (? IS NULL OR id=?) ORDER BY data DESC, id DESC", (documento, documento)):
        x = json.loads(d["clinica"])
        nuove = [m | {"n": n, "dubbi": _dubbi(m, x.get("dubbi", []))} for n, m in enumerate(x.get("misure", []))
                 if m.get("ripete") not in noti and not any(_stessa(m, v) for v in valori[d["id"]])]  # il riepilogo di un altro referto conta una volta sola
        if d["id"] in annullate:
            nuove = [{k: v for k, v in m.items() if k != "verificato"} for m in nuove]
        if nuove:
            esito.append((d, [m for m in nuove if not isinstance(m["valore"], str)], [m for m in nuove if isinstance(m["valore"], str)]))
    return esito


def conferma_scritte(c, documento, scelte, stato="confermato", chi=""):
    """Registra le misure guardate sul foglio: [{n, nome, data, valore, unita}]. L'intervallo è quello della scheda, se c'è: altrimenti resta vuoto."""
    aspettano = {(m["n"], m["nome"]): m for _, numeri, _ in scritte(c, documento) for m in numeri}
    for x in scelte:
        if not (m := aspettano.get((x["n"], x["nome"]))):
            raise Rifiutato("La scheda è cambiata nel frattempo: ricontrolla i valori")
        v = pulisci({"nome": m["nome"], "data": m["data"] or x["data"], "valore": x["valore"], "unita": x["unita"], "minimo": m.get("minimo"), "massimo": m.get("massimo"), "pagina": m.get("pagina")})
        inserita = c.execute("INSERT INTO valore(documento,data,nome,valore,unita,minimo,massimo,pagina,stato,verificato,unita_dedotta) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                             (documento, v["data"], v["nome"], v["valore"], v["unita"], v["minimo"], v["massimo"], v["pagina"], stato, chi, "" if v["unita"] else m.get("unita_dedotta", "")))
        # Se si corregge l'unità, riconoscere ancora la riga originale senza coprire una seconda misura.
        if v["unita"] != m["unita"]:
            c.execute("INSERT OR REPLACE INTO impostazione VALUES(?,?)", (f"unita_scheda:{documento}:{inserita.lastrowid}", m["unita"]))
    return len(scelte)


def registra_verificate(c, documento):
    """Le misure che Claude ha riletto sul foglio entrano già confermate, a suo nome. Quelle dell'utente e quelle che ha annullato non si toccano."""
    if db.leggi_impostazione(c, f"verifica_annullata:{documento}"):
        return 0
    c.execute("DELETE FROM valore WHERE documento=? AND verificato='Claude' AND stato='confermato'", (documento,))  # la scheda può essere stata corretta
    pronte = [m for _, numeri, _ in scritte(c, documento) for m in numeri if m.get("verificato") and m["data"]]
    return conferma_scritte(c, documento, pronte, chi="Claude")


def verificati(c):
    """I documenti con valori verificati da Claude: [(documento, quanti)]."""
    return [(d, d["quanti"]) for d in c.execute("""SELECT d.*, count(*) AS quanti FROM valore v JOIN documento d ON d.id=v.documento
                                                   WHERE v.verificato='Claude' AND v.stato='confermato' GROUP BY d.id ORDER BY d.data DESC, d.id DESC""")]


def annulla_verifica(c, documento):
    """I valori verificati da Claude tornano da confermare. Quelli confermati dall'utente non si toccano."""
    db.scrivi_impostazione(c, f"verifica_annullata:{documento}", "1")
    return c.execute("DELETE FROM valore WHERE documento=? AND verificato='Claude'", (documento,)).rowcount


def cartella(c):
    """Quanta cartella clinica c'è, per persona e in tutto (chiave None)."""
    esito = defaultdict(lambda: {"documenti": 0, "esami": 0, "valori": 0, "controllare": 0, "parole": 0, "limiti": 0})
    chi = {}
    for d in c.execute("SELECT id, persone, area, categoria FROM documento WHERE stato IN ('archiviato','mancante')"):
        chi[d["id"]] = [None, *(json.loads(d["persone"]) or [""])]
        if d["area"] == "Salute":
            for k in chi[d["id"]]:
                esito[k]["documenti"] += 1
                esito[k]["esami"] += d["categoria"] == "Esami di laboratorio"
    for v in c.execute("SELECT * FROM valore WHERE stato<>'scartato'"):
        for k in chi.get(v["documento"], ()):
            esito[k]["valori"] += 1
            esito[k]["controllare"] += v["stato"] == "proposto"
            esito[k]["limiti"] += v["stato"] == "confermato" and (v["minimo"], v["massimo"]) != (None, None)
    for d, numeri, parole in scritte(c):
        for k in chi[d["id"]]:
            esito[k]["valori"] += len(numeri) + len(parole)
            esito[k]["controllare"] += len(numeri)
            esito[k]["parole"] += len(parole)
    return dict(esito)


def persona(d):
    """La persona del documento, vuota se non è una sola."""
    p = json.loads(d["persone"])
    return p[0] if len(p) == 1 else ""


# (parole del nome, unità del foglio): (fattore, unità comune). Solo cambi di scala esatti della stessa misura.
SCALE = {(("emoglobina",), "g/dl"): (10, "g/L"), (("ematocrito",), "%"): (0.01, "L/L")}
PROTEZIONE = {("anti", "b", "epatite", "hbs")}  # il minimo è la protezione del vaccino, non un limite di malattia


def leggibile(r):
    """Una misura nella scala in cui si confronta con le altre. «foglio» è com'era scritta, se è diversa; «dedotta» dice che l'unità non è sul foglio."""
    r = dict(r)
    if "foglio" in r:
        return r
    dedotta = not r["unita"] and r.get("unita_dedotta") or ""
    r |= {"nome": r["nome"][:1].upper() + r["nome"][1:], "dedotta": bool(dedotta), "unita": r["unita"] or dedotta, "foglio": "", "protezione": None, "minimo": r.get("minimo"), "massimo": r.get("massimo")}
    if tuple(_parole(r["nome"])) in PROTEZIONE:
        r |= {"protezione": r["minimo"], "minimo": None}
    if isinstance(r["valore"], str):
        return r
    if scala := SCALE.get((tuple(_parole(r["nome"])), r["unita"].casefold())):
        r["foglio"] = f"{r['valore']:.10g}" + ("" if dedotta else f" {r['unita']}")
        r |= {k: None if r[k] is None else round(r[k] * scala[0], 6) for k in ("valore", "minimo", "massimo")} | {"unita": scala[1]}
    return r


def fuori(r):
    if "stato" in r.keys() and r["stato"] != "confermato":
        return False
    return (r["minimo"] is not None and r["valore"] < r["minimo"]) or (r["massimo"] is not None and r["valore"] > r["massimo"])


def ultime(righe):
    """Tutte le misure dell'ultimo giorno: due laboratori possono averne fatte due."""
    return [r for r in righe if r["data"] == righe[-1]["data"]]


def ultimo(righe):
    """La misura da mostrare. Se quel giorno ce n'è una fuori intervallo, è quella."""
    u = ultime(righe)
    return next((r for r in reversed(u) if fuori(r)), u[-1])


def serie(c):
    """[(persona, nome, unita, [righe in ordine di data])]. Persone e unità diverse restano separate."""
    s = defaultdict(list)
    for r in c.execute("""SELECT v.*, d.persone FROM valore v JOIN documento d ON d.id=v.documento
                          WHERE v.stato='confermato' AND d.stato IN ('archiviato','mancante') ORDER BY v.data"""):
        r = leggibile(r)
        s[(persona(r), r["nome"].casefold(), r["unita"])].append(r)
    return sorted(((k[0], g[-1]["nome"], g[-1]["unita"], g) for k, g in s.items()), key=lambda x: (x[0] == "", x[0], x[1].casefold()))
