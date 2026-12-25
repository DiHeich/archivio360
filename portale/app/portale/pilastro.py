"""Il terzo pilastro: quanto si è versato, quanto vale e quanto può valere anno per anno.

Le polizze sono le spese fisse nate da un documento di «Terzo pilastro». Versamenti e valori si leggono dai riassunti dei documenti, quindi
quando arriva la lettera dell'anno nuovo la pagina si aggiorna da sola. Le condizioni del contratto le scrive l'utente una volta, dalla polizza.

Garantita è solo la somma scritta nella polizza per la scadenza. La parte garantita negli anni in mezzo è un calcolo: parte dall'ultimo valore
comunicato, cresce con l'interesse tecnico e arriva a quella somma. Tutto il resto, fondi ed eccedenze, è una stima."""
import json
import re
from datetime import date

from . import acquisti, costi, db, fissi
from .archivio import Rifiutato

RENDIMENTI = (0, 2, 4)  # per cento all'anno, sui soli fondi
CAMPI = ("inizio", "garantito", "decesso", "tasso", "parte", "parte_data", "nei_fondi")
_IMPORTO = r"CHF (\d[\d'’]*(?:\.\d\d)?)"
_GIORNO = r"(\d\d)\.(\d\d)\.(\d{4})"


def _cent(t):
    return round(float(re.sub(r"['’]", "", t)) * 100)


def _trova(modello, testo):
    m = re.search(modello, testo, re.I)
    return _cent(m[1]) if m else None


def _iso(m):
    return f"{m[3]}-{m[2]}-{m[1]}"


def leggi(docs):
    """Che cosa dicono i documenti di una polizza: {versato: {anno: (cent, id)}, valori: [{giorno, totale, riscatto, eccedenze, documento}], eccedenza: (cent, giorno, id)}."""
    versato, valori, eccedenza = {}, {}, None
    for d in docs:
        t = d["riassunto"] or ""
        if d["tipo"] == "Attestato" and d["importo_cent"] and (m := re.search(r"versati nel (\d{4})", t)):
            versato[int(m[1])] = (d["importo_cent"], d["id"])
            continue
        if m := re.search(rf"{_IMPORTO} attribuiti il {_GIORNO}", t):
            giorno = f"{m[4]}-{m[3]}-{m[2]}"
            if not eccedenza or giorno > eccedenza[1]:
                eccedenza = (_cent(m[1]), giorno, d["id"])
            continue
        giorno = re.search(rf"\bal {_GIORNO}", t)
        if d["tipo"] not in ("Lettera", "Certificato") or not giorno:
            continue
        riscatto = _trova(rf"riscatto(?: della polizza [^:]*:)? {_IMPORTO}", t)
        parti = _trova(rf"parti acquisite {_IMPORTO}", t) or (_trova(rf"^Fondi della polizza [^:]*: {_IMPORTO}", t))
        ecc = _trova(rf"eccedenze {_IMPORTO}", t) or 0
        if riscatto is None and parti is None:
            continue
        # Con i fondi il valore è quello delle parti; senza, è il riscatto più le eccedenze. I premi pagati in anticipo non sono un valore.
        totale = parti if parti is not None else riscatto + ecc
        g = _iso(giorno)
        prima = valori.get(g, {})
        valori[g] = {"giorno": g, "totale": totale, "riscatto": riscatto + (0 if parti is not None else ecc) if riscatto is not None else prima.get("riscatto"), "eccedenze": ecc, "documento": d["id"]}
    return {"versato": versato, "valori": [valori[g] for g in sorted(valori)], "eccedenza": eccedenza}


def condizioni(c):
    return json.loads(db.leggi_impostazione(c, "pilastro", "{}"))


def salva(c, n, v):
    if not any(p["id"] == n for p in polizze(c)):
        raise Rifiutato("Questa polizza non esiste")
    try:
        tasso = float(str(v.get("tasso") or "0").replace(",", ".").replace("%", ""))
    except ValueError:
        raise Rifiutato("L'interesse non è un numero. Scrivi per esempio 1.25") from None
    if not 0 <= tasso <= 10:
        raise Rifiutato("L'interesse va da 0 a 10 per cento")
    pulite = {"tasso": tasso, "inizio": fissi._data(v.get("inizio")), "parte_data": fissi._data(v.get("parte_data"))} | {k: fissi.centesimi(v.get(k)) for k in ("garantito", "decesso", "parte", "nei_fondi")}
    if bool(pulite["parte"]) != bool(pulite["parte_data"]):
        raise Rifiutato("Della parte garantita servono l'importo e il giorno")
    db.scrivi_impostazione(c, "pilastro", json.dumps(condizioni(c) | {str(n): pulite}))


def _cifre(t):
    return re.sub(r"\D", "", t or "")


def polizze(c):
    """Le polizze attive, ognuna con quello che dicono i suoi documenti."""
    docs = c.execute("SELECT * FROM documento WHERE area=? AND categoria=? AND stato IN ('archiviato','mancante') AND doppione_di IS NULL ORDER BY data, id", costi.RISPARMIO).fetchall()
    suoi, esito, k = {d["id"] for d in docs}, [], condizioni(c)
    for f in c.execute("SELECT * FROM fisso WHERE stato='attivo' AND rinnovo IS NOT NULL ORDER BY rinnovo, id").fetchall():
        legati = {r[0] for r in c.execute("SELECT documento FROM fisso_documento WHERE fisso=?", (f["id"],))}
        if not legati & suoi:
            continue
        numero = _cifre(f["polizza"])
        della = [d for d in docs if d["id"] in legati or len(numero) >= 5 and re.search(rf"(?<!\d){numero}(?!\d)", f"{d['titolo']} {d['riassunto'] or ''}")]
        esito.append(dict(f) | leggi(della) | {"fine": f["rinnovo"], "premio": f["importo_cent"] or 0, "condizioni": dict.fromkeys(CAMPI) | k.get(str(f["id"]), {}), "documenti": della,
                                              "contratto": next((d for d in della if d["tipo"] == "Polizza"), None)})
    return esito


def _mesi_tra(da, a):
    """Quanti primi del mese cadono da `da` compreso ad `a` escluso: le rate si pagano il primo."""
    return max(0, (a.year - da.year) * 12 + a.month - da.month + (da.day == 1) - (a.day == 1))


def versamenti(p, pagati, oggi):
    """{anno: (cent, da dove)}. Da dove: attestato, pagamenti dell'anno in corso, contratto per gli anni senza attestato, futuro."""
    inizio = date.fromisoformat(p["condizioni"]["inizio"]) if p["condizioni"]["inizio"] else None
    fine, esito = date.fromisoformat(p["fine"]), {}
    if not inizio:
        inizio = date(min([*p["versato"], oggi.year]), 1, 1)
    for a in range(inizio.year, fine.year + 1):
        da, al = max(inizio, date(a, 1, 1)), min(fine, date(a + 1, 1, 1))
        if a in p["versato"]:
            esito[a] = (p["versato"][a][0], "attestato")
        elif a == oggi.year:
            restano = round(_mesi_tra(date(oggi.year + oggi.month // 12, oggi.month % 12 + 1, 1), al) * p["premio"] / p["ogni"]) if oggi.month < 12 else 0
            esito[a] = (pagati.get(a, 0) + restano, "pagamenti")
        else:
            esito[a] = (round(_mesi_tra(da, al) * p["premio"] / p["ogni"]), "contratto" if a < oggi.year else "futuro")
    return esito


def _interpola(valori, giorno):
    """Il valore a un giorno: quello comunicato entro un mese, altrimenti la retta tra i due vicini. (cent, comunicato), None fuori dai valori conosciuti."""
    g = giorno.toordinal()
    punti = [(date.fromisoformat(v["giorno"]).toordinal(), v["totale"]) for v in valori]
    vicino = min(punti, key=lambda x: abs(x[0] - g), default=None)
    if vicino and abs(vicino[0] - g) <= 32:
        return vicino[1], True
    prima, dopo = [x for x in punti if x[0] < g], [x for x in punti if x[0] > g]
    if not prima or not dopo:
        return None
    (g0, v0), (g1, v1) = prima[-1], dopo[0]
    return round(v0 + (v1 - v0) * (g - g0) / (g1 - g0)), False


def previsione(p, rendimento, oggi):
    """{anno: (parte garantita, fondi ed eccedenze)} in centesimi, al 31 dicembre e nell'ultimo anno alla scadenza. None se mancano le condizioni o i valori."""
    k, ultimo = p["condizioni"], p["valori"][-1] if p["valori"] else None
    if not ultimo or not k["garantito"]:
        return None
    fine, i = date.fromisoformat(p["fine"]), (k["tasso"] or 0) / 100
    da = date.fromisoformat(ultimo["giorno"])
    if k["parte"]:
        g0, v0 = date.fromisoformat(k["parte_data"]), k["parte"]
    elif k["nei_fondi"] or ultimo["riscatto"] is None:
        return None  # con i fondi il riscatto non dice quanto è la parte garantita: serve dal certificato
    else:
        g0, v0 = da, ultimo["totale"] - ultimo["eccedenze"]
    anni = (fine - g0).days / 365.25
    if anni <= 0:
        return None
    cresce = lambda t: (1 + i) ** t
    accumulo = lambda t: ((1 + i) ** t - 1) / i if i else t
    rata = (k["garantito"] - v0 * cresce(anni)) / accumulo(anni)  # quanto entra ogni anno, perché alla scadenza ci sia la somma promessa
    garantita = lambda g: v0 * cresce(t := (g - g0).days / 365.25) + rata * accumulo(t)
    r, entra = rendimento / 100, (k["nei_fondi"] or 0) + (p["eccedenza"][0] if p["eccedenza"] else 0)
    fondi0 = max(0, ultimo["totale"] - garantita(da))
    fondi = lambda t: fondi0 * (1 + r) ** t + entra * (((1 + r) ** t - 1) / r if r else t)
    esito = {}
    for a in range(oggi.year, fine.year + 1):
        g = min(fine, date(a, 12, 31))
        if g >= da:
            esito[a] = (round(garantita(g)), round(fondi((g - da).days / 365.25)))
    return esito


def pagati(c, elenco, nostro):
    """{polizza: {anno: cent}} dalle spese contate. Un movimento non dice il numero di polizza: lo dice l'importo del premio, se è di una sola."""
    esito = {p["id"]: {} for p in elenco}
    di_chi = {d["id"]: p["id"] for p in elenco for d in p["documenti"]}
    for x in acquisti.spese(c, nostro):
        if (x["area"], x["categoria"]) != costi.RISPARMIO or costi.conta(x) != "si":
            continue
        stessi = [p["id"] for p in elenco if p["premio"] and x["importo_cent"] % p["premio"] == 0]
        n, a = di_chi.get(x["id"]) or (stessi[0] if len(stessi) == 1 else None), int((x["pagato"] or x["data"] or "0")[:4])
        if n:
            esito[n][a] = esito[n].get(a, 0) + x["importo_cent"]
    return esito


def quadro(c, nostro, rendimento=2, oggi=None):
    """Tutto quello che serve alla pagina. Una riga per anno, con le polizze sommate; dopo la scadenza una polizza resta con la somma incassata."""
    oggi = oggi or date.today()
    elenco = polizze(c)
    soldi = pagati(c, elenco, nostro)
    for p in elenco:
        p["anni"] = versamenti(p, soldi[p["id"]], oggi)
        p["futuro"] = previsione(p, rendimento, oggi)
        p["finora"] = sum(x for a, (x, _) in p["anni"].items() if a <= oggi.year)
        p["da_contratto"] = [a for a, (_, da) in p["anni"].items() if da == "contratto"]
        p["ultimo"] = p["valori"][-1] if p["valori"] else None
        p["riscatto"] = next((v for v in reversed(p["valori"]) if v["riscatto"] is not None), None)
        p["alla_fine"] = p["futuro"] and p["futuro"][max(p["futuro"])]
    if not elenco:
        return {"polizze": [], "righe": []}
    con = [p for p in elenco if p["futuro"]]
    righe, versato = [], 0
    for a in range(min(min(p["anni"]) for p in elenco), max(max(p["anni"]) for p in elenco) + 1):
        messi = [p["anni"][a] for p in elenco if a in p["anni"]]
        versato += sum(x for x, _ in messi)
        r = {"anno": a, "messi": sum(x for x, _ in messi), "versato": versato, "da_contratto": any(da == "contratto" for _, da in messi), "futuro": a >= oggi.year, "valore": None, "calcolato": False, "garantita": None, "stima": None,
             "scade": [p for p in elenco if int(p["fine"][:4]) == a]}
        if a < oggi.year:
            v = [_interpola(p["valori"], date(a, 12, 31)) for p in elenco if min(p["anni"]) <= a]
            if v and all(v):
                r |= {"valore": sum(x for x, _ in v), "calcolato": not all(si for _, si in v)}
        elif con and len(con) == len(elenco):  # se di una polizza manca qualcosa il totale sarebbe sbagliato
            v = [p["futuro"].get(a) or p["alla_fine"] for p in elenco]
            r |= {"garantita": sum(x for x, _ in v), "stima": sum(x for _, x in v)}
            r["valore"] = r["garantita"] + r["stima"]
        righe.append(r)
    return {"polizze": elenco, "righe": righe, "finora": sum(p["finora"] for p in elenco), "oggi": sum(p["ultimo"]["totale"] for p in elenco if p["ultimo"]), "manca": [p for p in elenco if not p["futuro"]],
            "riscatto": sum(p["riscatto"]["riscatto"] for p in elenco) if all(p["riscatto"] for p in elenco) else None, "garantito": sum(p["condizioni"]["garantito"] or 0 for p in elenco),
            "alla_fine": righe[-1]["valore"], "tutto_versato": righe[-1]["versato"], "ultima": max(p["fine"] for p in elenco), "rendimento": rendimento}
