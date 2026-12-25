"""Quello che i documenti medici dicono: esami per immagini, farmaci, diagnosi, allergie, misure e dubbi di chi li ha letti.

Arriva dalle schede e si mostra com'è scritto: unità, limiti e date che mancano restano vuoti."""
import json
import math
from datetime import date

ESAMI = {"radiografia": "Radiografie", "tac": "TAC", "risonanza": "Risonanze", "ecografia": "Ecografie", "altro": "Altri esami"}
CONTIENE = {"immagini": "Con le immagini dell'esame", "referto": "Referti", "citata": "Documenti che ne parlano soltanto"}
TESTI = ("medici", "diagnosi", "allergie", "dubbi")


def _testo(v, massimo=300):
    return " ".join(str(v).split())[:massimo] if isinstance(v, str | int | float) and not isinstance(v, bool) else ""


def _giorno(v):
    try:
        return date.fromisoformat(v).isoformat()
    except (TypeError, ValueError):
        return None


def _elenco(v, tipo=dict):
    return [x for x in v if isinstance(x, tipo)][:500] if isinstance(v, list) else []


def norma_immagini(v):
    """Se non si capisce che cosa contiene, vale il meno: il documento ne parla soltanto."""
    esito = []
    for x in _elenco(v):
        esame, contiene = _testo(x.get("esame")).casefold(), _testo(x.get("contiene")).casefold()
        esito.append({"esame": esame if esame in ESAMI else "altro", "contiene": contiene if contiene in CONTIENE else "citata", "zona": _testo(x.get("zona")), "data": _giorno(x.get("data"))})
    return esito


def _rilettura(y):
    """Che cosa ha aggiunto chi ha riletto la misura sul foglio. Un dubbio vale più della verifica."""
    numero = lambda v: v if isinstance(v, int | float) and not isinstance(v, bool) and math.isfinite(v) else None
    x = {"originale": _testo(y.get("originale")), "unita_dedotta": "" if _testo(y.get("unita")) else _testo(y.get("unita_dedotta"), 30), "minimo": numero(y.get("minimo")), "massimo": numero(y.get("massimo")),
         "pagina": y.get("pagina") if type(y.get("pagina")) is int else None, "ripete": _testo(y.get("ripete"), 20), "dubbio": _testo(y.get("dubbio"))}
    x["verificato"] = "Claude" if y.get("verificato") == "Claude" and not x["dubbio"] else ""
    return {k: v for k, v in x.items() if v not in (None, "")}


def norma(v):
    """Un elenco che manca non c'è nemmeno qui: vuol dire che il documento non ne parla."""
    v = v if isinstance(v, dict) else {}
    x = {k: [t for y in _elenco(v.get(k), str) if (t := _testo(y))] for k in TESTI}
    x["farmaci"] = [{"nome": n, "dose": _testo(y.get("dose")), "data": _giorno(y.get("data"))} for y in _elenco(v.get("farmaci")) if (n := _testo(y.get("nome")))]
    x["misure"] = []
    for y in _elenco(v.get("misure")):
        nome, valore = _testo(y.get("nome")), y.get("valore")
        if isinstance(valore, bool) or not isinstance(valore, int | float) or not math.isfinite(valore):
            valore = _testo(valore)
        if nome and valore != "":
            x["misure"].append({"nome": nome, "valore": valore, "unita": _testo(y.get("unita"), 30), "data": _giorno(y.get("data"))} | _rilettura(y))
    return {k: y for k, y in x.items() if y}


def immagini(docs, esame=""):
    """(quanti documenti per esame, {contiene: [(documento, [esami])]}) per i documenti dati, nel loro ordine."""
    quanti, gruppi = dict.fromkeys(ESAMI, 0), {k: [] for k in CONTIENE}
    for d in docs:
        suoi = json.loads(d["immagini_mediche"])
        for e in {x["esame"] for x in suoi}:
            quanti[e] += 1
        for k, g in gruppi.items():
            if x := [y for y in suoi if y["contiene"] == k and esame in ("", y["esame"])]:
                g.append((d, x))
    return quanti, gruppi


def _per_nome(voci, chiave):
    """[[voci uguali, dalla più recente]], in ordine alfabetico. Senza una data sua, una voce vale quella del documento."""
    gruppi = {}
    for v in sorted(voci, key=lambda v: v["data"] or v["documento"]["data"] or "", reverse=True):
        gruppi.setdefault(chiave(v), []).append(v)
    return [g for _, g in sorted(gruppi.items())]


def raccogli(docs, scritte=None):
    """Tutto quello che dicono i documenti dati. «scritte» sono le misure ancora da mostrare qui, {documento: posti nella scheda}: le altre la pagina le mostra altrove."""
    testi, farmaci, misure = {k: {} for k in TESTI}, [], []
    for d in docs:
        x = json.loads(d["clinica"])
        for k in TESTI:
            for t in x.get(k, []):
                testi[k].setdefault(t.casefold(), (t, []))[1].append(d)
        farmaci += [f | {"documento": d} for f in x.get("farmaci", [])]
        misure += [m | {"documento": d} for n, m in enumerate(x.get("misure", [])) if scritte is None or n in scritte.get(d["id"], ())]
    return {k: list(v.values()) for k, v in testi.items()} | {"farmaci": _per_nome(farmaci, lambda f: f["nome"].casefold()),
                                                             "misure": _per_nome(misure, lambda m: (m["nome"].casefold(), m["unita"]))}
