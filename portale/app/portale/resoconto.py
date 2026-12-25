"""Il resoconto delle spese della casa: una tabella sola, da correggere sul posto.

Le righe vengono dal foglio importato, che resta com'è: le correzioni stanno a parte e si tolgono quando si vuole. Le fatture più nuove del foglio
vengono dai documenti: chi ha pagato e la quota cambiano anche il documento, perché la propria parte vale anche nelle Spese. Anno, data, nome, tipo e importo
corretti qui valgono solo qui: il documento, le Spese e le imposte restano come sono.

Effetto sul saldo = pagato dall'altro meno la sua quota. Positivo: l'utente deve soldi all'altro."""
import json
import re
from datetime import date

from . import casa, costi, db, persone
from .archivio import Rifiutato

DOC = ("paga_altro", "paga_nome", "altro_cent", "quota_cent", "quota_mano")
PAGANTI = ("io", "altro", "insieme")
SOLO_QUI = ("anno", "data", "nome", "genere", "importo")
AGGIUNTA = "aggiunta "  # davanti al documento che l'utente ha portato qui anche se è più vecchio del foglio
QUI = "qui "  # davanti alla chiave delle correzioni di una fattura che non toccano il suo documento
TARIFFA = re.compile(r"tassa base economie|comune \d+ ?mq", re.I)  # le note del foglio dove ognuno paga la tariffa della sua fascia


def paganti(v):
    """'io', 'altro', 'insieme', 'entrata' per i soldi che arrivano, 'incompleta' quando i pagamenti non coprono l'importo."""
    if v["importo"] and not (v["mia"] or v["sua"]) and not v.get("documento"):
        return "entrata"
    if abs(v["pago_io"] + v["pago_altro"] - v["importo"]) > 100:
        return "incompleta"
    return "insieme" if v["pago_io"] and v["pago_altro"] else "altro" if v["pago_altro"] else "io"


def _parti(c):
    return json.loads(db.leggi_impostazione(c, "casa_parti", "{}"))


# ---------- regole ----------
def _uguale(mia, sua, parte):
    """La regola spiega la quota se la differenza è un arrotondamento."""
    n = mia + sua
    return abs(mia - n * parte) <= max(1, min(30, n * .006))


def _riconosci(v, mia, sua, fisse, tariffe):
    if mia is None or not mia + sua:
        return "nessuna" if v["niente"] else "scegliere"
    if not mia or not sua:
        return "io" if mia else "altro"
    if v["consumi"] is not None and _uguale(mia, sua, v["consumi"]):
        return "consumi"
    for k in ("proprieta", "persone", "meta"):
        if k in fisse and _uguale(mia, sua, fisse[k]):
            return k
    return "tariffa" if v["genere"] in tariffe and abs(mia / (mia + sua) - tariffe[v["genere"]]) < .006 else "mano"


def _quote(v, dove=None):
    """Le due quote di una riga. Un'entrata non ne ha: conta quanto ne riceve ognuno."""
    x = dove or v
    return (x["importo"] - x["pago_altro"], x["pago_altro"]) if v["chi"] == "entrata" else (x["mia"], x["sua"])


def _con_regole(c, tutte):
    """Per ogni riga la regola che spiega la sua quota, e quelle che si possono scegliere. Le quote non cambiano."""
    fisse, ab = {"proprieta": 1 - casa.quota(c) / 100, "meta": .5, "io": 1, "altro": 0}, _parti(c).get("abitanti")
    if ab and sum(ab):
        fisse["persone"] = ab[0] / sum(ab)
    luce, tariffe = {a: [e["totali"]] for a, e in casa.energia(c).items()}, {}
    for r in c.execute("SELECT anno, dati FROM casa_energia"):  # un anno con due fogli ha una divisione per ogni fattura
        if not casa.energia(c)[r["anno"]]["foglio"]:
            luce[r["anno"]].append(json.loads(r["dati"])["totali"])
    for v in tutte:
        mia, sua = v["inizio"]["mia"], v["inizio"]["sua"]
        if "consumi" not in v:
            anno, genere = v["inizio"]["anno"], v["inizio"]["genere"]
            v["consumi"] = mia / (mia + sua) if genere == "Energia elettrica" and mia and sua and any(abs(t[0] * 100 - mia) < 100 and abs(t[1] * 100 - sua) < 100 for t in luce.get(anno, [])) else None
        if TARIFFA.search(v["nota"]) and mia and sua:
            tariffe[v["genere"]] = mia / (mia + sua)  # vale la più nuova
    for v in tutte:
        prima, adesso = _quote(v, v["inizio"]), _quote(v)
        v["regola_prima"] = "tariffa" if TARIFFA.search(v["nota"]) and all(prima) else _riconosci(v, *prima, fisse, tariffe)
        stessa = prima == adesso or None not in prima + adesso and sum(prima) and sum(adesso) and abs(prima[0] / sum(prima) * sum(adesso) - adesso[0]) <= 1
        v["regola"] = v["regola_prima"] if stessa else _riconosci(v, *adesso, fisse, tariffe)
        x = {k: fisse[k] for k in ("proprieta", "persone", "meta") if k in fisse}
        if v["chi"] != "entrata":
            x |= ({"tariffa": tariffe[v["genere"]]} if v["genere"] in tariffe else {}) | ({"consumi": v["consumi"]} if v["consumi"] is not None else {})
        v["parti_regole"] = x | {"io": 1, "altro": 0}
        v["percento"] = None if None in adesso or not sum(adesso) else round(100 * adesso[0] / sum(adesso))


def nomi_regole(c):
    """{regola: (nome, che cosa vuol dire)}"""
    p, q = _parti(c), casa.quota(c)
    io, altro, ab = p.get("io", ""), p.get("altro", ""), p.get("abitanti") or [1, 1]
    return {"proprieta": ("Proprietà", f"Secondo i millesimi: {100 - q}% a {io} e {q}% a {altro}."),
            "persone": ("Per persone", f"In proporzione a chi abita in casa: {ab[0]:g} con {io}, {ab[1]:g} con {altro}."),
            "meta": ("Metà e metà", "Due parti uguali."),
            "tariffa": ("Tariffa del Comune", "Ognuno paga la tassa della sua fascia di metri quadri. Scelta per una spesa nuova, usa le proporzioni dell'ultima divisa così."),
            "consumi": ("Consumi", "L'energia segue i contatori di ogni appartamento e delle auto, più la termopompa divisa come nella tabella qui sotto."),
            "io": (f"Tutta a {io}", f"La paga per intero {io}."), "altro": (f"Tutta a {altro}", f"La paga per intero {altro}."),
            "mano": ("Scritta a mano", "La quota non corrisponde a nessuna delle regole."), "scegliere": ("Da scegliere", "La spesa non è ancora divisa."),
            "nessuna": ("Nessuna divisione", "Non resta niente da dividere, per esempio perché l'ha rimborsata l'assicurazione.")}


def _pagato(x, n):
    """Quanto di un documento ha pagato l'altro: tutto, una parte o niente."""
    return n if x["paga_altro"] else min(x["altro_cent"] or 0, n)


def _nel_foglio(c, voci, fino):
    """I documenti che una riga del foglio conta già, anche quando valgono per l'anno dopo, come un premio pagato in anticipo. Una riga ne conta uno solo."""
    ultime = [v for v in map(casa.com_era, voci) if v["id"] > 0 and v["anno"] and v["anno"] >= fino - 1 and paganti(v) != "entrata"]
    esito, giorno = set(), lambda t: date.fromisoformat(t).toordinal() if t else 0
    for v, trovati in zip(ultime, casa.documenti_di(c, ultime).values()):
        uguali = [d for d in trovati if d["tipo"] == "Fattura" and d["importo_cent"] is not None and abs(d["importo_cent"] - v["importo"]) <= 5]
        if uguali:
            esito.add(min(uguali, key=lambda d: abs(giorno(d["data"]) - giorno(v["data"])))["id"])
    return esito


def _tutta_mia(c, d):
    """Se l'ultima fattura uguale dello stesso mittente l'utente l'ha tenuta tutta per sé, vale anche per questa: non si richiede ogni anno."""
    senza_numeri = lambda t: re.sub(r"[\d\W]+", " ", t).strip().lower()
    prima = next((x for x in c.execute("SELECT * FROM documento WHERE tipo='Fattura' AND mittente=? AND data<? AND importo_cent>0 AND quota_mano=1 AND quota_cent IS NOT NULL ORDER BY data DESC, id DESC", (d["mittente"], d["data"]))
                  if senza_numeri(x["titolo"]) == senza_numeri(d["titolo"])), None) if d["mittente"] else None
    return bool(prima) and prima["quota_cent"] == prima["importo_cent"] and not prima["paga_altro"]


def aperte(c, voci):
    """Le fatture della casa più nuove del foglio, con la quota del documento, oppure con una stima. Non sono ancora nel saldo."""
    parti, nostro = _parti(c), persone.nostro(c)
    fino = max((v["anno"] for v in map(casa.com_era, voci) if v["id"] > 0 and v["anno"] and paganti(v) != "entrata"), default=None)  # l'energia venduta dell'anno in corso non chiude l'anno
    if not parti or not fino:
        return []
    proposte = {d["id"]: d["parte"] for d in casa.da_dividere(c) if d["parte"] is not None}
    luce, esito, gia, aggiunte = {}, [], _nel_foglio(c, voci, fino), {k.removeprefix(AGGIUNTA) for k, (_, x) in _storia(c).items() if k.startswith(AGGIUNTA) and x}
    for a in range(fino + 1, date.today().year + 2):
        x = casa.in_corso(c, a)
        t = (x["conto"] or x["acconto"] or {}).get("totali")
        luce |= {f["id"]: t[0] / sum(t) if t and sum(t) else None for f in x["fatture"]}
    comune = lambda d: d["area"] == "Casa" or d["id"] in luce or d["categoria"] == "Casa e responsabilità civile" and any(re.search(m, d["titolo"], re.I) for _, m in casa.COMUNI)
    for d in c.execute("SELECT * FROM documento WHERE tipo='Fattura' AND importo_cent>0 AND stato IN ('archiviato','mancante') ORDER BY data, id"):
        a = costi.anno(d, True)
        if not a or d["id"] not in aggiunte and (a <= fino or d["id"] in gia or not comune(d)) or not nostro(d) or costi.conta(d) == "no":
            continue
        n, mia, stima = d["importo_cent"], d["quota_cent"], False
        niente = mia == 0 and not d["quota_mano"] and not _pagato(d, n)  # a carico di nessuno, per esempio rimborsata dall'assicurazione: non vuol dire che tocca tutta all'altro
        if niente:
            mia = None
        elif mia is None:
            mia, stima = (casa.ai_cinque(n * luce[d["id"]]) if luce.get(d["id"]) is not None else proposte.get(d["id"])), True
            if mia is None and d["id"] not in aggiunte and not d["paga_altro"] and _tutta_mia(c, d):
                mia, stima = n, False
        esito.append({"id": 0, "documento": d["id"], "chiave": d["id"], "anno": a, "data": d["data"], "nome": d["titolo"], "genere": next(g for g, m in casa.GENERI if re.search(m, d["titolo"], re.I)), "importo": n,
                      "pago_io": n - _pagato(d, n), "pago_altro": _pagato(d, n), "mia": mia, "sua": None if mia is None else n - mia, "aggiunta": d["id"] in aggiunte, "stima": stima and mia is not None, "niente": niente, "consumi": luce.get(d["id"]), "gruppo": "", "dubbi": [], "nota": ""})
    return esito


def aggiungibili(c, voci):
    """Le fatture della casa più vecchie che nessuna riga del foglio conta: l'utente può portarle qui una per una."""
    presenti = [v for v in voci if v["id"]]
    fino, nostro = max((v["anno"] for v in map(casa.com_era, presenti) if v["id"] > 0 and v["anno"]), default=0), persone.nostro(c)
    usati = {d["id"] for x in casa.documenti_di(c, presenti).values() for d in x} | {v["chiave"] for v in voci}
    return [d for d in c.execute("SELECT * FROM documento WHERE tipo='Fattura' AND area='Casa' AND importo_cent>0 AND stato IN ('archiviato','mancante') ORDER BY data DESC, id")
            if d["id"] not in usati and (costi.anno(d, True) or 9999) <= fino and nostro(d) and costi.conta(d) != "no"]


def _letto(chiave, testo):
    x = json.loads(testo)
    return {"altro_cent": None} | x if chiave.startswith("DOC-") else x  # le modifiche più vecchie non avevano il pagamento diviso


def _storia(c):
    """{chiave: (com'era all'inizio, com'è adesso)}"""
    esito = {}
    for r in c.execute("SELECT chiave, prima, dopo FROM casa_modifica ORDER BY id"):
        esito[r["chiave"]] = (esito.get(r["chiave"], (_letto(r["chiave"], r["prima"]),))[0], _letto(r["chiave"], r["dopo"]))
    return esito


def righe(c):
    """(righe nel saldo, righe non ancora nel saldo, fatture che per ora riguardano solo l'utente, voci tolte), ognuna con chi paga, l'effetto e i valori di prima delle modifiche."""
    voci, storia = casa.registro(c, True)[0], _storia(c)
    nuove = aperte(c, voci)
    for v in nuove:
        prima, dopo = storia.get(v["chiave"], ({}, {}))
        v["prima"] = {}
        if prima != dopo:
            if (suo := _pagato(prima, v["importo"])) != _pagato(dopo, v["importo"]):
                v["prima"] |= {"pago_io": v["importo"] - suo, "pago_altro": suo}
            if prima["quota_cent"] != dopo["quota_cent"]:
                v["prima"] |= {"mia": prima["quota_cent"], "sua": None if prima["quota_cent"] is None else v["importo"] - prima["quota_cent"]}
        qui = storia.get(QUI + v["chiave"], ({}, {}))[1]
        v["del_documento"] = {k: v[k] for k in (*casa.CAMBIABILI, "stima")}
        v["prima"] = {k: v[k] for k in qui} | v["prima"]
        v |= qui | ({"stima": False} if "mia" in qui else {})
        v["solo_qui"] = "importo" in qui  # con un importo diverso anche le quote e il pagamento non sono più quelli del documento
    for v in voci + nuove:
        v["tolta"] = bool(storia.get("tolta " + v["chiave"], ({}, {}))[1])
        v["niente"] = v.get("niente", False)
        v["chi"], v["effetto"] = paganti(v), None if v["sua"] is None else v["pago_altro"] - v["sua"]
        v["inizio"] = {k: v["prima"].get(k, v[k]) for k in casa.CAMBIABILI}
        v["fissa"] = v["id"] < 0  # nel foglio di partenza non c'è: viene dai movimenti
    _con_regole(c, voci + nuove)
    fuori = [v for v in nuove if not v["tolta"] and not v["pago_altro"] and not v["sua"]]
    return [v for v in voci if not v["tolta"]], [v for v in nuove if not v["tolta"] and v not in fuori], fuori, [v for v in voci + nuove if v["tolta"]]


def leggi(c, anno=None):
    voci, nuove, fuori, tolte = righe(c)
    tutte, del_foglio = voci + nuove, voci + [v for v in tolte if not v.get("documento")]
    anni = []
    for a in sorted({v["anno"] or 0 for v in tutte}, reverse=True):
        sue = sorted((v for v in tutte if (v["anno"] or 0) == a), key=lambda v: (v["effetto"] is None, v["data"] or "9", v["id"]))
        spese, dentro = [v for v in sue if v["chi"] != "entrata"], [v for v in sue if not v.get("documento")]
        somma = lambda k: sum(v[k] or 0 for v in spese)
        anni.append({"anno": a, "righe": sue, "importo": somma("importo"), "pago_io": somma("pago_io"), "pago_altro": somma("pago_altro"), "mia": somma("mia"), "sua": somma("sua"), "effetto": sum(v["effetto"] for v in dentro),
                     "aperto": sum(v["effetto"] or 0 for v in sue if v.get("documento")), "aperte": len(sue) - len(dentro)})
    totale = casa.registro(c)[1].get("totale") or {}
    foglio = totale.get("pago_altro", 0) - totale.get("sua", 0)
    passi = [("Il saldo scritto nel foglio", foglio), ("Energia ricalcolata con i contatori corretti", -sum(v["inizio"]["sua"] - v["foglio"][1] for v in del_foglio if v["foglio"])),
             ("Energia solare venduta che nel foglio manca", sum(v["inizio"]["pago_altro"] for v in del_foglio if v["fissa"]))]
    saldo = sum(v["effetto"] for v in voci)
    mie, via = sum(v["effetto"] - v["inizio"]["pago_altro"] + v["inizio"]["sua"] for v in del_foglio), sum(v["effetto"] for v in del_foglio if v["tolta"])
    passi += [("Le tue modifiche", mie), ("Le voci che hai tolto", -via), ("Differenze tra le righe del foglio e il suo totale", saldo - mie + via - sum(x for _, x in passi))]
    scelte = [x for x in anni if not anno or x["anno"] == anno]
    generi = {}
    for x in scelte:
        for v in x["righe"]:
            if v["chi"] != "entrata" and v["mia"] is not None:
                g = generi.setdefault(v["genere"], [0, 0])
                g[0], g[1] = g[0] + v["mia"], g[1] + v["sua"]
    entrate = [v for v in voci if v["chi"] == "entrata"]
    presenti = {v["chiave"] for v in tutte + tolte}
    nomi, usate = nomi_regole(c), {v["regola"] for v in tutte}
    return {"regole": nomi, "usate": [k for k in nomi if k in usate], "termopompa": casa.termopompa(c), "saldo": saldo, "aperto": sum(x["aperto"] for x in anni), "aperte": len(nuove), "fuori": fuori, "tolte": tolte, "aggiungibili": aggiungibili(c, tutte + fuori + tolte), "senza_quota": sum(v["regola"] == "scegliere" for v in fuori + nuove), "anni": anni, "scelte": scelte, "passi": [p for i, p in enumerate(passi) if not i or p[1]],
            "pagato": sum(v["pago_altro"] for v in voci if v["chi"] != "entrata"), "tocca": sum(v["sua"] for v in voci), "entrate": sum(v["pago_altro"] for v in entrate), "generi": sorted(generi.items(), key=lambda g: -sum(g[1])),
            "modificate": sum(bool(v["prima"]) for v in tutte + fuori), "perse": [k for k, (a, b) in _storia(c).items() if b and a != b and k not in presenti and not k.startswith(("DOC-", "tolta ", QUI, AGGIUNTA))], "annullabile": bool(c.execute("SELECT 1 FROM casa_modifica").fetchone())}


# ---------- correzioni ----------
def _cent(testo, importo=None):
    """«1'234.50», «1234,5» oppure, per una quota, «40%»."""
    t = re.sub(r"[\s'’]|CHF", "", str(testo), flags=re.I)
    if importo is not None and (m := re.fullmatch(r"(\d{1,3}(?:[.,]\d+)?)%", t)):
        n = round(importo * float(m[1].replace(",", ".")) / 100)
    elif re.fullmatch(r"\d{1,8}(?:[.,]\d{1,2})?", t):
        n = round(float(t.replace(",", ".")) * 100)
    else:
        raise Rifiutato("Scrivi un importo, per esempio 120.50" + (", o una percentuale, per esempio 40%" if importo is not None else ""))
    if importo is not None and n > importo:
        raise Rifiutato(f"Non può superare l'importo della spesa, {importo / 100:.2f}")
    return n


def _giorno(t):
    if not t.strip():
        return None
    m = re.fullmatch(r"(\d{1,2})[./](\d{1,2})[./](\d{4})", t.strip())
    try:
        return (date(int(m[3]), int(m[2]), int(m[1])) if m else date.fromisoformat(t.strip())).isoformat()
    except ValueError:
        raise Rifiutato("Scrivi la data così: 31.12.2026") from None


def _suo(v, valore, quanto):
    """Quanto ha pagato l'altro."""
    n = v["importo"]
    if valore == "meta":  # con un centesimo dispari il pagamento segue la quota, così in una spesa a metà nessuno resta in debito
        return v["sua"] if v["sua"] is not None and abs(2 * v["sua"] - n) <= 1 else n // 2
    return {"io": 0, "altro": n}[valore] if valore in ("io", "altro") else _cent(quanto, n)


def _nuovi(v, campo, valore, quanto):
    """I valori che cambiano in una riga del foglio. L'altra quota e chi ha pagato seguono da soli."""
    n, chi = v["importo"], paganti(v)
    if campo == "anno":
        if not re.fullmatch(r"20\d\d", valore.strip()) or int(valore) > date.today().year + 5:
            raise Rifiutato("Scrivi l'anno così: 2026")
        return {"anno": int(valore)}
    if campo == "data":
        return {"data": _giorno(valore)}
    if campo == "nome":
        if not (t := " ".join(valore.split())) or len(t) > 200:
            raise Rifiutato("Scrivi il nome della spesa, al massimo 200 caratteri")
        return {"nome": t}
    if campo == "genere":
        if valore not in [g for g, _ in casa.GENERI]:
            raise Rifiutato("Questo tipo non c'è nell'elenco")
        return {"genere": valore}
    if campo == "importo":
        if not (x := _cent(valore)):
            raise Rifiutato("L'importo deve essere più di zero")
        if chi == "entrata":
            return {"importo": x, "pago_altro": round(x * v["pago_altro"] / n)}
        pagato, diviso = v["pago_io"] + v["pago_altro"], (v["mia"] or 0) + (v["sua"] or 0)
        paga = {} if chi == "incompleta" else {"pago_altro": (y := round(x * v["pago_altro"] / pagato) if pagato else 0), "pago_io": x - y}
        quote = {"mia": (mia := round(x * v["mia"] / diviso)), "sua": x - mia} if diviso else {}
        return {"importo": x} | quote | paga
    if campo == "pagata" and chi != "entrata":
        suo = _suo(v, valore, quanto)
        return {"pago_io": n - suo, "pago_altro": suo}
    if campo == "regola":
        if valore not in v["parti_regole"]:
            raise Rifiutato("Questa regola non vale per questa spesa")
        prima = _quote(v, v["inizio"])
        if valore == v["regola_prima"] and n == v["inizio"]["importo"]:
            mia, sua = prima  # proprio la quota di partenza, con i suoi arrotondamenti
        else:
            sua = round(n * (prima[1] / sum(prima) if valore == v["regola_prima"] else 1 - v["parti_regole"][valore]))
            mia = n - sua
        return {"pago_altro": sua} if chi == "entrata" else {"mia": mia, "sua": sua}
    if campo in ("mia", "sua"):
        x = _cent(valore, n)
        mia = x if campo == "mia" else n - x
        return {"pago_altro": n - mia} if chi == "entrata" else {"mia": mia, "sua": n - mia}
    raise Rifiutato("Questa casella non si modifica")


def _scrivi(c, passo, chiave, prima, dopo):
    c.execute("INSERT INTO casa_modifica(passo,chiave,prima,dopo,quando) VALUES(?,?,?,?,?)", (passo, chiave, json.dumps(prima, ensure_ascii=False), json.dumps(dopo, ensure_ascii=False), db.iso()))


def _passo(c):
    return (c.execute("SELECT max(passo) FROM casa_modifica").fetchone()[0] or 0) + 1


def _documento(c, id_):
    d = c.execute("SELECT * FROM documento WHERE id=?", (id_,)).fetchone()
    return d and {k: d[k] for k in DOC}


def _metti(c, id_, x):
    c.execute("UPDATE documento SET paga_altro=:paga_altro, paga_nome=:paga_nome, altro_cent=:altro_cent, quota_cent=:quota_cent, quota_mano=:quota_mano WHERE id=:id", x | {"id": id_})


def cambia(c, chiave, campo, valore, quanto=""):
    """Una casella. Restituisce la frase da dire, vuota se non è cambiato niente."""
    with db.transazione(c):
        v = next((v for x in righe(c)[:3] for v in x if v["chiave"] == chiave), None)
        if not v:
            raise Rifiutato("Questa riga non c'è più: ricarica la pagina")
        if v.get("documento") and (campo in SOLO_QUI or v["solo_qui"]):
            chiave = QUI + chiave
            prima = _storia(c).get(chiave, ({}, {}))[1]
            dopo = {k: x for k, x in (prima | _nuovi(v, campo, valore, quanto)).items() if x != v["del_documento"][k]}
            if "importo" not in dopo:  # tornato all'importo del documento, valgono di nuovo le sue quote
                dopo = {k: x for k, x in dopo.items() if k in SOLO_QUI}
            if dopo == prima:
                return ""
        elif v.get("documento"):
            prima = _documento(c, chiave)
            if campo == "pagata":
                suo, tutta = (n := _suo(v, valore, quanto)), n == v["importo"]
                dopo = prima | {"paga_altro": int(tutta), "paga_nome": _parti(c)["altro"] if tutta else "", "altro_cent": suo if suo and not tutta else None}
            elif campo in ("mia", "sua"):
                x = _cent(valore, v["importo"])
                dopo = prima | {"quota_cent": x if campo == "mia" else v["importo"] - x, "quota_mano": 1}
            elif campo == "regola" and valore in v["parti_regole"]:
                inizio = _storia(c).get(chiave, (prima,))[0]
                if valore == v["regola_prima"]:
                    dopo = prima | {k: inizio[k] for k in ("quota_cent", "quota_mano")}
                elif valore == "consumi":  # segue i contatori finché non arriva il foglio dell'anno
                    dopo = prima | {"quota_cent": None, "quota_mano": 0}
                else:
                    dopo = prima | {"quota_cent": casa.ai_cinque(v["importo"] * v["parti_regole"][valore]), "quota_mano": 1}
            else:
                raise Rifiutato("Questa casella non si modifica" if campo != "regola" else "Questa regola non vale per questa spesa")
            if all(dopo[k] == prima[k] for k in ("paga_altro", "altro_cent", "quota_cent")):
                return ""
            _metti(c, chiave, dopo)
        else:
            prima = {k: v[k] for k in v["prima"]}
            dopo = {k: x for k, x in (prima | _nuovi(v, campo, valore, quanto)).items() if x != v["inizio"][k]}  # tornata al valore del foglio, non è più una modifica
            if dopo == prima:
                return ""
        _scrivi(c, _passo(c), chiave, prima, dopo)
        db.annota(c, db.TU, f"resoconto della casa, {v['nome'][:80]}: {campo}")
    return f"Spostata nel {valore.strip()}. La data e il documento restano com'erano" if campo == "anno" else "Salvato"


def togli(c, chiave, si=True):
    """Toglie una voce dal resoconto, o la rimette. Il documento e il foglio restano dove sono."""
    with db.transazione(c):
        v = next((v for x in righe(c) for v in x if v["chiave"] == chiave), None)
        if not v or v["tolta"] == si:
            raise Rifiutato("Questa riga non c'è più: ricarica la pagina")
        _scrivi(c, _passo(c), "tolta " + chiave, {} if si else {"tolta": 1}, {"tolta": 1} if si else {})
        db.annota(c, db.TU, f"resoconto della casa, {v['nome'][:80]}: {'voce tolta' if si else 'voce rimessa'}")
    return "Voce tolta: la trovi in fondo, tra le voci tolte" if si else "Voce rimessa"


def aggiungi(c, chiave, si=True):
    """Porta nel resoconto una fattura più vecchia del foglio, ancora senza quota se non ce l'ha già, o la leva."""
    with db.transazione(c):
        chiave = (re.match(r"\s*(DOC-\d+)", chiave) or [None, ""])[1]
        d = next((d for d in aggiungibili(c, [v for x in righe(c) for v in x]) if d["id"] == chiave), None) if si else _storia(c).get(AGGIUNTA + chiave, ({}, {}))[1]
        if not d:
            raise Rifiutato("Scegli una fattura dall'elenco" if si else "Questa riga non c'è più: ricarica la pagina")
        _scrivi(c, _passo(c), AGGIUNTA + chiave, {} if si else {"aggiunta": 1}, {"aggiunta": 1} if si else {})
        db.annota(c, db.TU, f"resoconto della casa, {chiave}: {'aggiunta' if si else 'levata'}")
    return ("Aggiunta, adesso scegli la sua quota" if d["quota_cent"] is None else "Aggiunta con la quota del documento") if si else "Levata dal resoconto"


def annulla(c):
    """Toglie l'ultima modifica, o l'ultimo ripristino."""
    with db.transazione(c):
        ultime = c.execute("SELECT * FROM casa_modifica WHERE passo=(SELECT max(passo) FROM casa_modifica)").fetchall()
        altrove = 0
        for r in ultime:
            if r["chiave"].startswith("DOC-"):
                if _documento(c, r["chiave"]) == _letto(r["chiave"], r["dopo"]):
                    _metti(c, r["chiave"], _letto(r["chiave"], r["prima"]))
                else:  # nel frattempo è stato corretto nella sua scheda: vale quello
                    altrove += 1
            c.execute("DELETE FROM casa_modifica WHERE id=?", (r["id"],))
        db.annota(c, db.TU, "resoconto della casa: ultima modifica annullata")
    return "Niente da annullare" if not ultime else "Il documento è stato cambiato nella sua scheda: l'ho lasciato così" if altrove else "Ultima modifica annullata"


def ripristina(c, chiave=""):
    """I valori di partenza di una riga, o di tutte. Anche questo si può annullare."""
    with db.transazione(c):
        passo, fatte = _passo(c), 0
        for k, (inizio, adesso) in _storia(c).items():
            if chiave and k not in (chiave, QUI + chiave) or inizio == adesso or k.startswith(("tolta ", AGGIUNTA)):
                continue
            if k.startswith("DOC-"):
                if _documento(c, k) != adesso:
                    continue
                _metti(c, k, inizio)
            else:
                inizio = {}
            _scrivi(c, passo, k, adesso, inizio)
            fatte += 1
        db.annota(c, db.TU, f"resoconto della casa: {fatte} righe ai valori di partenza")
    return "Valori di partenza rimessi" if fatte else "Non c'era niente da rimettere"
