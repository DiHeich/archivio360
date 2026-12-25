"""Le spese della casa divise con chi abita nell'altro appartamento.

I conti già fatti arrivano dai fogli Excel e restano come sono: se qualcosa non torna si segnala, non si corregge.
Per l'anno in corso la divisione dell'energia si calcola con la stessa regola dell'ultimo foglio, sulle letture dei contatori.
"""
import csv
import io
import json
import re
from collections import Counter, defaultdict
from calendar import monthrange
from datetime import date, datetime, timedelta

from openpyxl import load_workbook

from . import costi, db, impostazioni, persone
from .vista_casa import M3, MESI  # noqa: F401
from .archivio import Rifiutato

CONTATORI = {"mio": "Appartamento", "altro": "Appartamento", "auto_mio": "Auto", "auto_altro": "Auto", "pompa": "Termopompa", "sole": "Produzione solare",
             "rete": "Comprata dalla rete", "immessa": "Venduta alla rete"}
FOGLI = {"termopompa": "pompa", "produzione fotovoltaico": "sole"}
GENERI = [("Fotovoltaico", r"fotovolt|solar|sussidio"), ("Energia elettrica", r"energia elettrica"), ("Acqua potabile", r"acqua potabil"), ("Canalizzazione", r"canalizz"),
          ("Assicurazione stabile", r"assic|asscir"), ("Rifiuti", r"r[iu]+fiut"), ("Altro", r"")]
COMUNI = [("Assicurazione stabile", r"assicurazione.*(stabil|edific)"), ("Acqua potabile", r"acqua potabil"), ("Canalizzazione", r"canalizz")]  # fatture in comune, dal titolo del documento
MASSIMO = 10_000_000
NUMERO = re.compile(r",?\s*\(?\b(?:polizza\s*(?:n\.?|nr\.?|no\.?|numero)?|n\.|nr\.?|no\.|numero)\s*\d[\d./-]{4,}\)?", re.I)  # numeri di polizza e di fattura


def _piatto(t):
    return " ".join(str(t).split())


def _cent(v):
    return int(round(float(v) * 100)) if isinstance(v, (int, float)) and not isinstance(v, bool) else 0


def _somma(valori):
    return sum(v for v in valori if isinstance(v, (int, float)))


def ripartisci(kwh, mq, abitanti, costo=None, prezzo=None):
    """La regola dei fogli: ognuno paga il suo appartamento e la sua auto; della termopompa un terzo (acqua calda) va a persone e due terzi (riscaldamento) a metri quadri.
    Con `costo` il totale della fattura si divide secondo le percentuali che ne escono, perché una parte dei consumi l'ha coperta il sole.
    Tutto è una coppia: (mia parte, parte dell'altro)."""
    boiler, caldo = kwh["pompa"] / 3, kwh["pompa"] * 2 / 3
    parti = [{"casa": kwh[k], "acqua calda": boiler * abitanti[i] / sum(abitanti), "riscaldamento": caldo * mq[i] / sum(mq)} for i, k in enumerate(("mio", "altro"))]
    somme = [sum(p.values()) for p in parti]
    if costo is not None:
        prezzo = costo / sum(somme) if sum(somme) else 0
    return {"parti": [{k: v * prezzo for k, v in p.items()} for p in parti], "totali": [s * prezzo for s in somme], "percentuale": somme[0] / sum(somme) if sum(somme) else None}


# ---------- fogli Excel ----------
def _mese(v):
    """'AAAA-MM' da una data, da '2024-05 (12.05.2024)' o da ' Maggio`2024'. Un intervallo di mesi non è un mese."""
    if isinstance(v, datetime):
        return f"{v:%Y-%m}"
    t = _piatto(v or "")
    if m := re.match(r"(\d{4})-(\d{2})\b", t):
        return m[0]
    if (m := re.match(r"([a-z]{3})[a-z]*\W*(\d{4})", t, re.I)) and m[1].lower() in M3:
        return f"{m[2]}-{M3.index(m[1].lower()) + 1:02d}"
    return None


def _in_kwh(intestazione):
    return 1 if re.match(r"kwh|.*\(kwh\)", _piatto(intestazione or "").lower()) else 1000


def _etichette(foglio):
    """{testo: numero che lo segue sulla stessa riga}."""
    esito = {}
    for riga in foglio.iter_rows():
        nome = None
        for x in riga:
            if isinstance(x.value, str) and _piatto(x.value):
                nome = _piatto(x.value)
            elif nome and isinstance(x.value, (int, float)) and not isinstance(x.value, bool):
                esito.setdefault(nome, float(x.value))
                nome = None
    return esito


def _contatore(righe):
    """Letture mensili in kWh di un foglio, i kWh scritti a mano in una colonna accanto a valori in Wh, quanti ne perde il conto del foglio, e quanti non hanno una misura.

    Se accanto c'è la stessa cifra misurata, vale la misura: quella a mano è solo arrotondata."""
    capo = next((i for i, r in enumerate(righe[:3]) if len(r) > 1 and isinstance(r[1], str)), None)
    if capo is None:
        return {}, 0, 0, 0
    diviso, mesi, a_mano, persi, stima = _in_kwh(righe[capo][1]), {}, 0, 0, 0
    for r in righe[capo + 1:]:
        m, v = _mese(r[0]), r[1]
        if not m or not isinstance(v, (int, float)):
            continue
        mano = r[2] if len(r) > 2 and diviso == 1000 and isinstance(r[2], (int, float)) else None
        mesi[m] = mano if mano is not None and abs(mano - v / diviso) >= 1 else v / diviso
        if mano is not None:
            a_mano += mano
            persi += mesi[m] - mano / 1000
            stima += mano if abs(mano - v / diviso) >= 1 else 0
    return mesi, a_mano, persi, stima


def _progressivo(letture):
    """Consumi per mese da un contatore che cresce sempre: [(quando, valore)] in ordine."""
    fine = {}
    for quando, v in letture:
        fine[f"{quando:%Y-%m}"] = v
    mesi, prima = {}, letture[0][1] if letture else 0
    for m, v in fine.items():
        mesi[m] = max(0, v - prima)
        prima = v
    return mesi


def _nomi(testi, modello):
    return list(dict.fromkeys(m[1].strip() for t in testi if (m := re.fullmatch(modello, t, re.I))))


def _chi(c, nomi):
    """(io, l'altro) tra i due nomi scritti nel foglio."""
    fam = persone.famiglia(c)
    noti = {f["nome"] for f in fam}
    miei = [n for n in nomi if persone.chi(n, fam) in noti]
    if len(nomi) != 2 or len(miei) != 1:
        raise Rifiutato("Nel foglio servono due persone, e una sola deve essere della famiglia (pagina Impostazioni)")
    return miei[0], next(n for n in nomi if n != miei[0])


def leggi_foglio(c, dati):
    """Riconosce il tipo di foglio dal contenuto. Restituisce ('energia', {...}) oppure ('voci', {...})."""
    try:
        valori, formule = (load_workbook(io.BytesIO(dati), data_only=v, read_only=False) for v in (True, False))
    except Exception:
        raise Rifiutato("Il file Excel non si apre") from None
    for f in valori:
        if any(isinstance(x.value, str) and x.value.lower().startswith("quota parte") for x in f[1]):
            return "voci", _registro(c, f) | {"foglio": f.title}
        testi = _etichette(f)
        if "Consumo annuale SES" in testi:
            return "energia", _annuale(c, testi)
        if "Costo totale" in testi and any(t.startswith("Parte consumo") for t in testi):
            return "energia", _consumi(c, valori, formule, f.title)
    raise Rifiutato("Non riconosco questo foglio: serve quello dei consumi o quello delle spese divise")


def _mq_e_abitanti(testi, io, altro):
    mq = [testi[f"Metri quadri appartamento {n}"] for n in (io, altro)]
    sopra, sotto = testi["Persone appartamento secondo piano"], testi["Persone appartamento pian terreno"]
    return mq, sopra, sotto


def _annuale(c, t):
    """Il foglio semplice: tutto quello che non è termopompa è dell'altro, perché il mio appartamento aveva un contratto a parte."""
    io, altro = _chi(c, _nomi(t, r"Totale (.+)"))
    mq, sopra, sotto = _mq_e_abitanti(t, io, altro)
    # Chi abita sopra si capisce dai conti già fatti: la quota dell'acqua calda è in proporzione alle persone.
    ab = [sopra, sotto] if (t[f"Fattura Boiler {io}"] > t[f"Fattura Boiler {altro}"]) == (sopra > sotto) else [sotto, sopra]
    if f"Fattura SES {altro}" not in t:
        raise Rifiutato("In questo foglio manca la parte dell'appartamento: è una prova, non la divisione finale")
    anno = int(t["Anno"])
    parti = [{"casa": t.get(f"Fattura SES {n}", 0), "acqua calda": t[f"Fattura Boiler {n}"], "riscaldamento": t[f"Fattura riscaldamento {n}"]} for n in (io, altro)]
    totali, costo = [t[f"Totale {n}"] for n in (io, altro)], t["Fattura SES (kWh)"]
    return {"periodo": str(anno), "anno": anno, "io": io, "altro": altro, "costo": costo, "comprati": t["Consumo annuale SES"] * 1000, "prodotti": None, "mq": mq, "abitanti": ab,
            "kwh": {"mio": 0, "altro": (t["Consumo annuale SES"] - t["Consumo annuale termopompa"]) * 1000, "pompa": t["Consumo annuale termopompa"] * 1000},
            "parti": parti, "totali": totali, "mesi": {}, "avvisi": [], "corretto": None}


def _consumi(c, valori, formule, titolo):
    t = _etichette(valori[titolo])
    io, altro = _chi(c, _nomi(t, r"Parte consumo (.+?) \(senza termopompa\)"))
    mq, sopra, sotto = _mq_e_abitanti(t, io, altro)
    formula = next((str(r[4].value) for r in formule[titolo].iter_rows() if len(r) > 4 and _piatto(r[0].value or "").startswith(f"Parte consumo {io} ")), "").lower()
    lato = "sopra" if formula.count("sopra") > formula.count("sotto") else "sotto"
    ab = [sopra, sotto] if lato == "sopra" else [sotto, sopra]
    mesi, avvisi, stimati, manca = {}, [], 0, {"mio": 0.0, "altro": 0.0}
    righe = {f.title: [tuple(x) for x in f.iter_rows(values_only=True)] for f in valori}
    pompa = next((_contatore(r)[0] for n, r in righe.items() if n.lower() == "termopompa"), {})
    if not pompa:
        raise Rifiutato("Nel foglio Termopompa non trovo i mesi")
    anno, periodo = int(min(pompa)[:4]), f"{min(pompa)}/{max(pompa)}"
    for nome, r in righe.items():
        n = nome.lower()
        quale = FOGLI.get(n)
        if n.startswith("contatore"):
            quale = ("auto_" if "auto" in n else "") + ("mio" if lato in n else "altro")
        if not quale or not r:
            continue
        chi = quale.removeprefix("auto_")
        if str(r[0][0]).lower() == "entity_id":  # storico di Home Assistant
            letture = [(x[2], float(x[1])) for x in r[1:] if isinstance(x[2], datetime) and isinstance(x[1], (int, float))]
            dentro = [x for x in letture if x[0].year == anno]
            if not dentro:
                continue
            mesi[quale] = _progressivo(dentro)
            if (troppo := letture[-1][1] - dentro[-1][1]) > 1:
                avvisi.append(f"{nome}: l'ultima lettura è del {letture[-1][0]:%d.%m.%Y}, dopo la fine dell'anno. Nel foglio ci sono {troppo:.1f} kWh in più, che appartengono all'anno dopo.")
                manca[chi] -= troppo
            continue
        m, a_mano, persi, stima = _contatore(r)
        if a_mano:
            avvisi.append(f"{nome}: {a_mano:g} kWh scritti a mano sono sommati a valori in Wh, quindi contano mille volte meno. Nel foglio mancano {persi:.1f} kWh." + (f" Di questi mesi il contatore non ha una misura completa: i {stima:g} kWh sono una stima, da confermare." if stima else ""))
            manca[chi] += persi
            stimati += stima
        if altri := {k[:4] for k in m} - {str(anno)}:
            avvisi.append(f"{nome}: le date dicono {', '.join(sorted(altri))} invece di {anno}. Ho letto i valori come {anno}.")
            m = {f"{anno}{k[4:]}": v for k, v in m.items()}
        if sum(m.values()) > 300 and len(m) == 12 and max(m.values()) > .6 * sum(m.values()):
            quando = max(m, key=m.get)
            avvisi.append(f"{nome}: {m[quando]:.0f} kWh sono tutti in {costi.MESI[int(quando[5:]) - 1]}. Può essere la somma di più mesi.")
        mesi[quale] = m
    comprati, costo = t["Totale SES"], t["Costo totale"]
    letture = [r for r in righe[titolo] if isinstance(r[0], datetime) and len(r) > 2 and all(isinstance(x, (int, float)) for x in r[1:3])]
    if letture and min(r[0] for r in letture).year == anno:
        a, z = min(letture, key=lambda r: r[0]), max(letture, key=lambda r: r[0])
        veri = z[1] - a[1] + z[2] - a[2]
        if abs(veri - comprati) > 1:
            avvisi.append(f"{titolo}: il totale di {comprati:.0f} kWh è la somma di tutte le letture divisa per 100. Tra la prima e l'ultima lettura il contatore segna {veri:.0f} kWh: cambia il prezzo al kWh.")
    kwh = {"mio": t[f"Parte consumo {io} (senza termopompa)"], "altro": t[f"Parte consumo {altro} (senza termopompa)"], "pompa": t["Parte consumo Termopompa"]}
    diviso = io in t and altro in t  # «Ripartizione costi»: il totale della fattura diviso secondo le percentuali
    totali = [t[n] if diviso else t[f"Totale spesa {n}"] for n in (io, altro)]
    conto = ripartisci(kwh, mq, ab, costo=costo if diviso else None, prezzo=costo / comprati)
    if any(abs(a - b) > .02 for a, b in zip(conto["totali"], totali)):
        avvisi.append("Rifacendo il conto con la regola del foglio escono " + " e ".join(f"{x:.2f}" for x in conto["totali"]) + ": la regola di quest'anno è diversa.")
    corretto = giusto = None
    if diviso and any(manca.values()):
        giusti = {**kwh, "mio": kwh["mio"] + manca["mio"], "altro": kwh["altro"] + manca["altro"]}
        giusto = {"kwh": giusti} | {k: v for k, v in ripartisci(giusti, mq, ab, costo=costo).items() if k != "percentuale"}
        corretto = giusto["totali"]
    return {"periodo": periodo, "anno": anno, "io": io, "altro": altro, "costo": costo, "comprati": comprati, "prodotti": sum(mesi["sole"].values()) if mesi.get("sole") else None, "mq": mq,
            "abitanti": ab, "kwh": kwh, "parti": conto["parti"], "totali": totali, "mesi": mesi, "avvisi": avvisi, "corretto": corretto, "giusto": giusto, "stimati": stimati}


def _registro(c, foglio):
    """L'elenco delle spese divise, con chi ha pagato e quanto tocca a ognuno."""
    righe = list(foglio.iter_rows(values_only=True))
    capo = [_piatto(x or "") for x in righe[0]]
    io, altro = _chi(c, _nomi(capo, r"Quota parte (.+)"))
    dove = lambda modello: next((i for i, t in enumerate(capo) if re.match(modello, t, re.I)), None)
    primo = lambda n: re.escape(n.split()[0])
    k = {"rif": dove(r"Fattura"), "data": dove(r"Data$"), "nome": dove(r"Nome"), "importo": dove(r"Importo"), "pago_io": dove(rf"Totale pagato {primo(io)}"), "pago_altro": dove(rf"Totale pagato {primo(altro)}"),
         "mia": dove(rf"Quota parte {primo(io)}"), "sua": dove(rf"Quota parte {primo(altro)}"), "nota": dove(rf"{primo(altro)}$")}
    if any(v is None for n, v in k.items() if n != "nota"):
        raise Rifiutato("Nel foglio delle spese manca una colonna: servono fattura, data, nome, importo, pagato e quota di ognuno")
    voci, anno, gruppo, totale = [], None, "", {}
    for n_riga, r in enumerate(righe[1:], 2):
        prima = _piatto(r[k["rif"]] if r[k["rif"]] is not None else "")
        if prima.upper() == "TOTALE":
            totale = {n: _cent(r[k[n]]) for n in ("pago_altro", "sua", "pago_io", "mia")}
            break
        if r[k["importo"]] is None:
            if prima:
                m = re.search(r"\b(20\d\d)\b", prima)
                anno, gruppo = int(m[1]) if m else None, "" if m else prima.capitalize()
            continue
        quando, nome = r[k["data"]], _piatto(r[k["nome"]] or prima)
        suo = anno or (quando.year if isinstance(quando, datetime) else None)
        if not anno and suo and (m := re.search(r"\b(20\d\d)$", nome)) and int(m[1]) < suo:  # la fattura del 2021 arrivata nel 2022
            suo = int(m[1])
        voci.append({"riga": n_riga, "anno": suo, "gruppo": gruppo, "rif": prima, "data": f"{quando:%Y-%m-%d}" if isinstance(quando, datetime) else None,
                     "nome": nome.replace("\ufffd", "°"), "genere": next(g for g, m in GENERI if re.search(m, nome, re.I)), **{n: _cent(r[k[n]]) for n in ("importo", "pago_io", "pago_altro", "mia", "sua")},
                     "nota": _piatto(r[k["nota"]] or "").replace("\ufffd", "'") if k["nota"] is not None else ""})
    if not voci:
        raise Rifiutato("Nel foglio delle spese non c'è nessuna voce")
    return {"io": io, "altro": altro, "voci": voci, "totale": totale, "colonne": k}


# ---------- letture dei contatori esportate dai portali ----------
def _testo(dati):
    try:
        t = dati.decode("utf-8-sig")
    except UnicodeDecodeError:
        t = dati.decode("cp1252", "replace")
    return t.replace("\ufeff", "")


def _numero(t):
    t = t.strip()
    return float(t.replace(",", ".") if "," in t and "." not in t else t.replace(",", ""))


def _quarti(mese):
    """Quanti quarti d'ora ha un mese nei file di SES: a marzo ne mancano quattro per l'ora legale, a ottobre quelli in più non ci sono."""
    a, m = map(int, mese.split("-"))
    return monthrange(a, m)[1] * 96 - (4 if m == 3 else 0)


def curva_ses(righe):
    """La curva di carico di mySES, un valore ogni quarto d'ora: (contatore, {mese: kWh}, {mese: quarti d'ora senza misura}). L'ora scritta è la fine dell'intervallo.

    Il file non dice se l'energia è comprata o venduta: di notte il sole non produce, quindi chi di notte segna sempre zero è l'energia venduta."""
    mesi, letti, notte = defaultdict(float), defaultdict(int), []
    for r in righe[1:]:
        quando, v = r.split(";")[:2]
        q = datetime.strptime(quando, "%d.%m.%Y %H:%M") - timedelta(minutes=15)
        mese = f"{q:%Y-%m}"
        mesi[mese] += 0
        if v.strip():  # una cella vuota è una misura che manca, non uno zero
            kwh = _numero(v)
            mesi[mese] += kwh
            letti[mese] += 1
            if q.hour in (23, 0, 1, 2):
                notte.append(kwh)
    chi = "immessa" if len(notte) >= 16 and not any(notte) and any(mesi.values()) else "rete"
    return chi, {m: v for m, v in mesi.items() if letti[m]}, {m: max(0, _quarti(m) - letti[m]) for m in mesi if letti[m]}


def leggi_letture(dati):
    """(contatore che il file dice da sé oppure None, {mese: kWh}, {mese: quarti d'ora che mancano}). Shelly, SolarEdge, curva di carico SES, storico di Home Assistant, stazione di ricarica."""
    righe = [x for x in _testo(dati).splitlines() if x.strip()]
    if not righe:
        raise Rifiutato("Il file è vuoto")
    mesi, capo = defaultdict(float), righe[0].lower()
    try:
        if capo.startswith("data;consumi"):
            return curva_ses(righe)
        if capo.startswith("entity_id,"):
            letture = [(datetime.fromisoformat(r[2].replace("Z", "+00:00")).astimezone(), float(r[1])) for r in csv.reader(righe[1:]) if re.fullmatch(r"-?[\d.]+", r[1])]
            if len({r[0] for r in csv.reader(righe[1:])}) > 1:
                raise Rifiutato("Il file contiene più contatori: esportane uno alla volta")
            return None, _progressivo(sorted(letture)), {}
        if "shelly" in capo or any(re.match(r"\s*ore\s*,", r, re.I) for r in righe[:3]):
            blocco, blocchi, unita = "", defaultdict(dict), 1000
            for r in righe:
                p = [x.strip() for x in r.split(",")]
                if len(p) == 1:
                    blocco = p[0].lower()
                elif p[0].lower() == "ore":
                    unita = _in_kwh(p[1])
                elif m := re.match(r"(\d\d)/(\d\d)/(\d{4})", p[0]):
                    if m[1] != "01":
                        raise Rifiutato("Il file è giorno per giorno: esporta i consumi per mese")
                    blocchi[blocco][f"{m[3]}-{m[2]}"] = float(p[1]) / unita
            b = blocchi.get("totale") or blocchi.get("consumo")
            if b:
                return None, b, {}
        elif capo.startswith(('"time"', "time,")) or "energia fornita" in capo:
            unita = 1 if "kwh" in capo else 1000
            for r in csv.reader(righe[1:]):
                m = re.match(r"(?:\d\d/)?(\d\d)/(\d{4}|\d\d)\b", r[0].strip())
                mesi[f"{int(m[2]) + (2000 if len(m[2]) == 2 else 0)}-{m[1]}"] += _numero(r[1]) / unita
            return "sole" if "produzione" in capo else None, dict(mesi), {}
    except (ValueError, IndexError, TypeError):
        raise Rifiutato("Il file dei consumi è rovinato o in un formato nuovo") from None
    raise Rifiutato("Non riconosco questo file di consumi")


def salva_di_casa(c, dati):
    """Le letture di Home Assistant. Un contatore e quello che ha preso il suo posto, con lo stesso nome e un «+», diventano uno solo."""
    insieme = defaultdict(lambda: defaultdict(float))
    for k, mesi in dati.items():
        for m, v in mesi.items():
            insieme[k.removesuffix("+")][m] += float(v)
    return sum(salva_letture(c, k, mesi, "casa") for k, mesi in insieme.items())


def salva_letture(c, contatore, mesi, fonte, mancano=None):
    """Quando il file dice quante misure mancano, un file più povero non prende il posto di uno più completo."""
    if contatore not in CONTATORI:
        raise Rifiutato("Scegli di quale contatore sono le letture")
    puliti, prima = [], {r["mese"]: r["mancano"] for r in c.execute("SELECT * FROM casa_lettura WHERE contatore=? AND fonte=?", (contatore, fonte))}
    for m, v in mesi.items():
        buchi = (mancano or {}).get(m)
        if buchi is not None and prima.get(m) is not None and prima[m] < buchi:
            continue
        v = float(v)
        if not re.fullmatch(r"20\d\d-(0[1-9]|1[0-2])", str(m)) or not -1 <= v < 100_000:
            raise Rifiutato("Una lettura del contatore non è valida")
        puliti.append((contatore, m, max(0.0, v), fonte, db.iso(), buchi))
    c.executemany("INSERT INTO casa_lettura(contatore,mese,kwh,fonte,aggiornato,mancano) VALUES(?,?,?,?,?,?) ON CONFLICT(contatore,mese,fonte) DO UPDATE SET kwh=excluded.kwh, aggiornato=excluded.aggiornato, mancano=excluded.mancano", puliti)
    return len(puliti)


def letture(c, anno, wallbox=True):
    """{contatore: [12 valori o None]}. Per ogni mese vale una fonte sola: il foglio, poi un file, poi lo Shelly letto direttamente, poi Home Assistant. Nel mese in corso un file è già vecchio e viene dopo.

    Se allo Shelly mancano misure e Home Assistant ne ha di più, vale Home Assistant: nessuno dei due può contare energia mai passata.
    Le ricariche del cloud Wallbox valgono solo nei mesi scelti dall'utente, e lì vengono prima di tutto. Con `wallbox` falso, i valori che ci sarebbero senza."""
    scelti = mesi_wallbox(c) if wallbox else []
    per, buchi = defaultdict(lambda: defaultdict(float)), set()
    for r in c.execute("SELECT * FROM casa_lettura WHERE mese LIKE ?", (f"{anno}-%",)):
        if r["fonte"] == "wallbox" and r["mese"] not in scelti:
            continue
        if r["fonte"] == "shelly" and (r["mancano"] or 0) > 8:
            buchi.add((r["contatore"], r["mese"]))
        per[r["contatore"], r["mese"]][r["fonte"].split(" ")[0]] += r["kwh"]
    esito, ora = {k: [None] * 12 for k in CONTATORI}, date.today().isoformat()[:7]
    for (quale, mese), f in per.items():
        ordine = ("wallbox", "shelly", "casa", "file", "foglio") if mese == ora else ("wallbox", "foglio", "file", "shelly", "casa")
        if (quale, mese) in buchi and f.get("casa", 0) > f["shelly"]:
            del f["shelly"]
        esito[quale][int(mese[5:]) - 1] = next(f[x] for x in ordine if x in f)
    return esito


# ---------- importazione ----------
def importa(c, dati, nome="", contatore=""):
    """Un file caricato dall'utente o dal PC. Restituisce la frase da mostrare."""
    if len(dati) > MASSIMO:
        raise Rifiutato("Il file supera 10 MB")
    nome = re.split(r"[\\/]", nome)[-1][:120]
    if not dati.startswith(b"PK"):
        suo, mesi, mancano = leggi_letture(dati)
        with db.transazione(c):
            n = salva_letture(c, suo or contatore, mesi, "file", mancano)
        return f"{n} mesi di letture salvati." if n else "Queste letture c'erano già, e più complete."
    tipo, x = leggi_foglio(c, dati)
    with db.transazione(c):
        parti = json.loads(db.leggi_impostazione(c, "casa_parti", "{}"))
        if tipo == "energia":
            c.execute("INSERT INTO casa_energia VALUES(?,?,?,?,?) ON CONFLICT(periodo) DO UPDATE SET dati=excluded.dati, file=excluded.file, caricato=excluded.caricato",
                      (x["periodo"], x["anno"], json.dumps(x, ensure_ascii=False), nome, db.iso()))
            fonte = f"foglio {x['periodo']}"
            c.execute("DELETE FROM casa_lettura WHERE fonte=?", (fonte,))
            for quale, mesi in x["mesi"].items():
                salva_letture(c, quale, mesi, fonte)
            if x["anno"] >= parti.get("anno", 0):
                parti |= {"io": x["io"].split()[0], "altro": x["altro"].split()[0], "mq": x["mq"], "abitanti": x["abitanti"], "anno": x["anno"]}
            esito = f"Energia {x['anno']} importata" + (f", {len(x['avvisi'])} cose da controllare." if x["avvisi"] else ".")
        else:
            prima = {(r["rif"], r["importo"], r["nome"][:12].casefold()): r for r in c.execute("SELECT * FROM casa_voce")}
            cambi = [f"{v['nome']} ({v['anno']}): la quota di {x['altro'].split()[0]} era {p['sua'] / 100:.2f}, ora è {v['sua'] / 100:.2f}." for v in x["voci"]
                     if (p := prima.get((v["rif"], v["importo"], v["nome"][:12].casefold()))) and abs(p["sua"] - v["sua"]) > 1]
            c.execute("INSERT OR REPLACE INTO casa_foglio VALUES(1,?,?,?)", (nome, dati, db.iso()))
            c.execute("DELETE FROM casa_voce")
            c.executemany("INSERT INTO casa_voce(anno,gruppo,rif,data,nome,genere,importo,pago_io,pago_altro,mia,sua,nota) VALUES(:anno,:gruppo,:rif,:data,:nome,:genere,:importo,:pago_io,:pago_altro,:mia,:sua,:nota)", x["voci"])
            db.scrivi_impostazione(c, "casa_registro", json.dumps({"file": nome, "caricato": db.iso(), "totale": x["totale"], "cambi": cambi if prima else []}, ensure_ascii=False))
            parti = {"io": x["io"].split()[0], "altro": x["altro"].split()[0]} | parti
            esito = f"{len(x['voci'])} spese divise importate" + (f", {len(cambi)} quote diverse dal foglio di prima." if prima and cambi else ".")
        db.scrivi_impostazione(c, "casa_parti", json.dumps(parti, ensure_ascii=False))
    return esito


# ---------- quello che si vede ----------
def quota(c):
    """Quanto della casa è dell'altro appartamento, in per cento: l'energia venduta si divide così."""
    return int(impostazioni.leggi(c, "casa_quota"))


def compratore(c):
    """Il nome di chi compra l'energia solare, in minuscolo. Vuoto finché l'utente non lo scrive nelle impostazioni."""
    return impostazioni.leggi(c, "casa_solare").lower()


def _anno_venduta(giorno):
    """L'energia venduta si paga ogni trimestre dopo la sua fine, e l'ultimo dell'anno tra marzo e aprile dell'anno dopo."""
    return int(giorno[:4]) - (giorno[5:7] < "05")


def accrediti(c):
    """{anno: centesimi} dell'energia solare venduta, letti dai movimenti del conto."""
    esito, chi = defaultdict(int), compratore(c)
    if not chi:
        return {}
    for r in c.execute("SELECT data, importo_cent FROM movimento WHERE importo_cent<0 AND valuta='CHF' AND instr(lower(descrizione), ?)", (chi,)):
        esito[_anno_venduta(r["data"])] -= r["importo_cent"]
    return dict(esito)


def venduta(c, voci):
    """Le entrate dell'energia venduta che il foglio delle spese non ha ancora, una riga per anno. Quelle che il foglio ha già non si contano due volte.

    Hanno la stessa forma dei sussidi nel foglio: la parte dell'altro conta come già pagata. Il numero negativo le distingue dalle righe del foglio."""
    if not json.loads(db.leggi_impostazione(c, "casa_parti", "{}")):
        return []
    esito, q, chi = [], quota(c), compratore(c)
    sigla = "".join(p[0] for p in chi.split())  # nel foglio il nome può essere abbreviato alle iniziali
    nomi = "|".join(["energie rinnovabili", re.escape(chi), *([rf"\b{re.escape(sigla)}\b"] if len(sigla) > 2 else [])])
    for anno, cent in sorted(accrediti(c).items()):
        gia = sum(v["importo"] for v in voci if v["anno"] == anno and not (v["mia"] or v["sua"]) and re.search(nomi, f"{v['rif']} {v['nome']}", re.I))
        if (resta := cent - gia) > 5:
            esito.append({"id": -anno, "anno": anno, "gruppo": "", "rif": "", "data": None, "nome": f"Energia solare venduta {anno}", "genere": "Fotovoltaico", "importo": resta, "pago_io": 0,
                          "pago_altro": round(resta * q / 100), "mia": 0, "sua": 0, "nota": "", "foglio": None})
    return esito


def energia(c):
    """{anno: conto dell'energia}, sommando i fogli dello stesso anno. Dove l'utente ha scelto i valori corretti valgono quelli, e «foglio» dice che cosa c'era prima."""
    esito, scelti = {}, json.loads(db.leggi_impostazione(c, "casa_corretti", "[]"))
    for r in c.execute("SELECT * FROM casa_energia ORDER BY periodo"):
        x = json.loads(r["dati"])
        a = esito.setdefault(r["anno"], {"costo": 0, "comprati": 0, "kwh": defaultdict(float), "parti": [defaultdict(float), defaultdict(float)], "totali": [0, 0], "avvisi": [], "corretto": None, "correggibile": False, "foglio": None, "stimati": 0, "file": [], "prodotti": 0})
        for k in ("costo", "comprati"):
            a[k] += x[k]
        a["prodotti"] = a["prodotti"] + (x["prodotti"] or 0)
        for k, v in x["kwh"].items():
            a["kwh"][k] += v
        for i in (0, 1):
            a["totali"][i] += x["totali"][i]
            for k, v in x["parti"][i].items():
                a["parti"][i][k] += v
        a["avvisi"] += x["avvisi"]
        a["corretto"] = x["corretto"] or a["corretto"]
        a["file"].append(r["file"])
        if x.get("giusto"):
            a["correggibile"] = True
            if r["anno"] in scelti:
                a["foglio"], a["corretto"], a["stimati"] = list(a["totali"]), None, x.get("stimati", 0)
                for i in (0, 1):
                    a["totali"][i] += x["giusto"]["totali"][i] - x["totali"][i]
                    for k, v in x["giusto"]["parti"][i].items():
                        a["parti"][i][k] += v - x["parti"][i][k]
                for k, v in x["giusto"]["kwh"].items():
                    a["kwh"][k] += v - x["kwh"][k]
    return esito


def usa_corretti(c, anno, si):
    """La scelta dell'utente per un anno: i valori corretti, oppure quelli del foglio. Il foglio importato resta com'è."""
    e = energia(c).get(anno)
    if not e or not e["correggibile"]:
        raise Rifiutato("Per quest'anno non ci sono valori corretti")
    scelti = set(json.loads(db.leggi_impostazione(c, "casa_corretti", "[]"))) - {anno} | ({anno} if si else set())
    db.scrivi_impostazione(c, "casa_corretti", json.dumps(sorted(scelti)))
    db.annota(c, db.TU, f"energia della casa {anno}: {'valori corretti' if si else 'valori del foglio'}")


def controlla(v, quota_altro):
    """Che cosa non torna in una spesa del registro. `quota_altro` è la proprietà dell'altro appartamento, in per cento."""
    esito = []
    if v["mia"] or v["sua"]:
        if abs(v["mia"] + v["sua"] - v["importo"]) > 5:
            esito.append(f"le due quote fanno {(v['mia'] + v['sua']) / 100:.2f} su {v['importo'] / 100:.2f}")
        if abs(v["pago_io"] + v["pago_altro"] - v["importo"]) > 100:
            esito.append(f"risultano pagati {(v['pago_io'] + v['pago_altro']) / 100:.2f} su {v['importo'] / 100:.2f}")
        meta = abs(v["mia"] - v["sua"]) <= 5
        if (meta or abs(v["sua"] / v["importo"] - quota_altro / 100) < .005) and "1/3" in v["nota"]:
            esito.append("la nota dice a persone, un terzo e due terzi, ma la divisione è un'altra")
    return esito


def metti_chiavi(voci):
    """Come si riconosce una riga del foglio: il suo numero cambia a ogni foglio caricato, questi dati no."""
    uguali = Counter()
    for v in voci:
        k = f"{v['anno']}|{v['rif']}|{v['importo']}|{v['nome']}"
        uguali[k] += 1
        v["chiave"] = k if uguali[k] == 1 else f"{k}|{uguali[k]}"


CAMBIABILI = ("anno", "data", "nome", "genere", "importo", "pago_io", "pago_altro", "mia", "sua")  # quello che si corregge a mano nel resoconto


def com_era(v):
    """La riga prima delle correzioni a mano. I documenti si cercano sempre da qui: spostare o correggere una spesa non deve farla contare due volte."""
    return v | v.get("prima", {})


def registro(c, tolte=False):
    """Le spese divise con le correzioni a mano. Le voci tolte dal resoconto non ci sono, salvo chiederle: hanno «tolta»."""
    voci, conti = [dict(r) | {"foglio": None} for r in c.execute("SELECT * FROM casa_voce ORDER BY id")], energia(c)
    metti_chiavi(voci)
    for a, e in conti.items():  # dove valgono i valori corretti, la stessa energia si divide così anche tra le spese
        luce = [v for v in voci if v["anno"] == a and v["genere"] == "Energia elettrica"]
        if e["foglio"] and abs(sum(v["importo"] for v in luce) - e["costo"] * 100) < 100:
            for v in luce:
                mia = round(v["importo"] * e["totali"][0] / sum(e["totali"]))
                v |= {"foglio": [v["mia"], v["sua"]], "mia": mia, "sua": v["importo"] - mia}
    voci += [v | {"chiave": f"venduta {v['anno']}"} for v in venduta(c, voci)]
    q, corrette = quota(c), {r["chiave"]: json.loads(r["dopo"]) for r in c.execute("SELECT chiave, dopo FROM casa_modifica ORDER BY id")}
    for v in voci:
        nuovi = corrette.get(v["chiave"], {})
        v["prima"] = {k: v[k] for k in nuovi}  # il valore di partenza resta sempre accanto alla correzione
        v |= nuovi
        v["dubbi"], v["tolta"] = controlla(v, q), bool(corrette.get("tolta " + v["chiave"]))
    return [v for v in voci if tolte or not v["tolta"]], json.loads(db.leggi_impostazione(c, "casa_registro", "{}"))


def regole(voci):
    """{genere: {anno: [percentuali mie diverse tra loro]}}: si vede subito quando la regola cambia."""
    esito = defaultdict(lambda: defaultdict(list))
    for v in voci:
        if v["anno"] and (v["mia"] or v["sua"]) and v["genere"] != "Altro":
            p = round(100 * v["mia"] / (v["mia"] + v["sua"]))
            if p not in esito[v["genere"]][v["anno"]]:
                esito[v["genere"]][v["anno"]].append(p)
    return {g: dict(a) for g, a in esito.items()}


def bollette(c, anno):
    """Le fatture dell'energia di casa già in archivio, con i kWh se la scheda li riporta. Fuori quelle di chi non è in famiglia."""
    nostro, esito = persone.nostro(c), []
    for d in c.execute("SELECT * FROM documento WHERE area='Casa' AND categoria='Energia e acqua' AND tipo='Fattura' AND importo_cent>0 AND stato IN ('archiviato','mancante') ORDER BY data"):
        kwh = re.search(r"\b(\d[\d'’]*(?:\.\d+)?) ?kWh\b", " ".join(json.loads(d["parole"])) + " " + (d["riassunto"] or ""))
        if costi.anno(d, True) == anno and nostro(d) and kwh:
            esito.append({"id": d["id"], "titolo": d["titolo"], "data": d["data"], "importo": d["importo_cent"], "kwh": float(re.sub(r"['’]", "", kwh[1])), "paga": d["paga_nome"] if d["paga_altro"] else ""})
    return esito


PERIODO = re.compile(r"\bdal (\d\d)\.(\d\d)\.(\d{4}) al (\d\d)\.(\d\d)\.(\d{4})")


def quanto_manca(quarti):
    """Quarti d'ora in parole: «45 minuti», «17 ore», «12 giorni»."""
    if quarti < 4:
        return f"{quarti * 15} minuti"
    n, una, tante = (round(quarti / 4), "ora", "ore") if quarti < 192 else (round(quarti / 96), "giorno", "giorni")
    return f"{n} {una if n == 1 else tante}"


def stabile(c, anno):
    """Tutto lo stabile, mese per mese: comprato, venduto e prodotto, e quanto fanno insieme i contatori interni. None se il contatore di SES non ha letture.

    Il contatore di SES non divide i due appartamenti, però dice se le letture interne stanno in piedi: insieme non possono superare quello che la casa ha usato."""
    l = letture(c, anno)
    if not any(l["rete"]):
        return None
    buchi = {(r["contatore"], int(r["mese"][5:]) - 1): r["mancano"] for r in c.execute("SELECT * FROM casa_lettura WHERE mese LIKE ? AND fonte='file' AND mancano>0", (f"{anno}-%",))}
    interni, mesi = ("mio", "altro", "auto_mio", "auto_altro", "pompa"), []
    for i in range(12):
        rete, immessa, sole = (l[k][i] for k in ("rete", "immessa", "sole"))
        completo = not any(buchi.get((k, i), 0) >= 96 for k in ("rete", "immessa"))
        casa = rete + sole - immessa if completo and None not in (rete, immessa, sole) else None
        somma = _somma(l[k][i] for k in interni) if all(l[k][i] is not None for k in ("mio", "altro", "pompa")) else None
        mesi.append({"rete": rete, "immessa": immessa, "sole": sole, "casa": casa, "somma": somma, "resto": casa - somma if None not in (casa, somma) else None, "corrente": f"{anno}-{i + 1:02d}" == db.iso()[:7], "mancano": max(buchi.get((k, i), 0) for k in ("rete", "immessa"))})
    pieni = [m for m in mesi if m["resto"] is not None]
    avvisi = [f"Nel mese di {MESI[i]} i contatori interni fanno {-m['resto']:.0f} kWh in più di quanti ne ha usati la casa: una lettura comprende energia di altri mesi." for i, m in enumerate(mesi) if m["resto"] is not None and m["resto"] < -20]
    fatture = []
    for f in bollette(c, anno):
        d = c.execute("SELECT * FROM documento WHERE id=?", (f["id"],)).fetchone()
        if not (p := PERIODO.search(f"{d['titolo']} {d['riassunto'] or ''}")):
            continue
        g1, m1, a1, g2, m2, a2 = map(int, p.groups())
        if a1 == a2 == anno and g1 == 1 and 1 <= m1 <= m2 <= 12 and g2 == monthrange(a2, m2)[1] and None not in l["rete"][m1 - 1:m2]:
            fatture.append(f | {"contatore": sum(l["rete"][m1 - 1:m2]), "mancano": sum(buchi.get(("rete", i), 0) for i in range(m1 - 1, m2))})
    conto = c.execute("SELECT sum(json_extract(dati,'$.comprati')) FROM casa_energia WHERE anno=?", (anno,)).fetchone()[0]
    return {"mesi": mesi, "totali": {k: _somma(m[k] for m in mesi) for k in ("rete", "immessa", "sole")}, "casa": _somma(m["casa"] for m in pieni), "somma": _somma(m["somma"] for m in pieni), "confrontati": len(pieni),
            "avvisi": avvisi, "fatture": fatture, "foglio": conto}


MISURE = [("prodotta", "Prodotta"), ("mia", "{io}"), ("auto-mia", "Auto di {io}"), ("sua", "{altro}"), ("auto-sua", "Auto di {altro}"), ("venduta", "Venduta")]


def confronto(c):
    """{anno: {misura: [12 kWh o None]}}, dal più nuovo. Il consumo di ognuno è il suo appartamento con la sua parte di termopompa, secondo la regola di quell'anno, e l'auto a parte. None vuol dire che la lettura manca."""
    parti, regole = json.loads(db.leggi_impostazione(c, "casa_parti", "{}")), {}
    for r in c.execute("SELECT anno, dati FROM casa_energia ORDER BY periodo"):
        regole[r["anno"]] = json.loads(r["dati"])
    esito = {}
    for (a,) in c.execute("SELECT DISTINCT CAST(substr(mese,1,4) AS INTEGER) FROM casa_lettura ORDER BY 1 DESC").fetchall():
        l, regola = letture(c, a), regole.get(a) or parti
        x = {"prodotta": l["sole"], "venduta": l["immessa"], **{k: [None] * 12 for k in ("mia", "auto-mia", "sua", "auto-sua")}}
        for i in range(12):
            for misura, k, n in (("mia", "mio", 0), ("sua", "altro", 1)):
                if regola.get("mq") and l[k][i] and l["pompa"][i] is not None:  # un appartamento abitato non segna mai zero: lì il contatore non c'era ancora
                    p = ripartisci({"mio": 0, "altro": 0, "pompa": l["pompa"][i]}, regola["mq"], regola["abitanti"], prezzo=1)["totali"]
                    x[misura][i], x["auto-" + misura][i] = l[k][i] + p[n], l["auto_" + k][i] or 0
        if any(any(v) for v in x.values()):
            esito[a] = x
    return esito


def ancora_intere(c):
    """{documento: anno} delle bollette dell'energia contate per intero nelle spese, perché dell'anno manca ancora il foglio dei consumi."""
    if not db.leggi_impostazione(c, "casa_parti", ""):
        return {}
    con_foglio, esito = {r[0] for r in c.execute("SELECT anno FROM casa_energia")}, {}
    for a in {costi.anno(d, True) for d in c.execute("SELECT * FROM documento WHERE area='Casa' AND categoria='Energia e acqua'")} - {None} - con_foglio:
        if a < max(con_foglio, default=a):  # più vecchie della divisione: allora la casa non era in comune
            continue
        for f in bollette(c, a):
            d = c.execute("SELECT * FROM documento WHERE id=?", (f["id"],)).fetchone()
            if d["quota_cent"] is None and costi.conta(d) == "si":
                esito[f["id"]] = a
    return esito


def pagamenti(c, v, chi):
    """{bolletta: chi l'ha pagata} per una riga dell'energia: dal movimento sul conto, o dal foglio. Dice anche quando il pagamento non si trova. Non cambia nessun conto.

    La bolletta si paga al netto dell'energia venduta nello stesso trimestre."""
    esito = {}
    for f in bollette(c, v["anno"]) if v["genere"] == "Energia elettrica" else []:
        d = c.execute("SELECT * FROM documento WHERE id=?", (f["id"],)).fetchone()
        venduta_ = c.execute("SELECT coalesce(sum(importo_cent),0) FROM documento WHERE mittente=? AND data=? AND id<>? AND importo_cent>0 AND titolo LIKE '%venduta%' AND stato IN ('archiviato','mancante')", (d["mittente"], d["data"], d["id"])).fetchone()[0]
        netto, parole = f["importo"] - venduta_, [p for p in re.findall(r"\w{6,}", (d["mittente"] or "").lower())]
        m = next((m for m in c.execute("SELECT * FROM movimento WHERE importo_cent IN (?,?) AND data BETWEEN ? AND date(?,'+120 days') ORDER BY data", (netto, f["importo"], f["data"], f["data"])) if any(p in m["descrizione"].lower() for p in parole)), None)
        if f["paga"]:
            esito[f["id"]] = f"Pagata da {f['paga']}"
        elif m:
            esito[f["id"]] = f"Pagata dal tuo conto il {date.fromisoformat(m['data']):%d.%m.%Y}, CHF {m['importo_cent'] / 100:.2f}"
        elif v["pago_altro"] and abs(netto - v["pago_altro"]) <= 5:
            esito[f["id"]] = f"Pagata da {chi}, dice il foglio"
        elif v["pago_io"]:
            esito[f["id"]] = "Pagata da te, dice il foglio. Il pagamento non è tra i movimenti caricati"
    return esito


def in_corso(c, anno):
    """La divisione provvisoria dell'energia di un anno senza foglio, con la regola dell'ultimo foglio. None se mancano ancora le letture."""
    parti, l = json.loads(db.leggi_impostazione(c, "casa_parti", "{}")), letture(c, anno)
    fatture = bollette(c, anno)
    kwh = {k: _somma(l[k]) for k in CONTATORI}
    esito = {"fatture": fatture, "fatturato": sum(f["importo"] for f in fatture) / 100, "kwh_fatturati": sum(f["kwh"] for f in fatture), "mancano": [k for k in ("mio", "altro", "pompa") if not any(l[k])], "conto": None, "stima": None, "stima_kwh": 0, "acconto": None}
    prezzo = esito["fatturato"] / esito["kwh_fatturati"] if esito["kwh_fatturati"] else None
    if prezzo and kwh["rete"] > esito["kwh_fatturati"]:  # energia già comprata che SES non ha ancora fatturato
        esito["stima_kwh"] = kwh["rete"] - esito["kwh_fatturati"]
        esito["stima"] = esito["stima_kwh"] * prezzo
    if not parti.get("mq") or esito["mancano"]:
        prima = max(((a, e) for a, e in energia(c).items() if a < anno and sum(e["totali"]) and e["kwh"]["mio"]), default=None, key=lambda x: x[0])
        if prima and prezzo:  # senza i contatori interni si può solo dividere come l'ultimo anno chiuso: una stima, mai una quota
            a, e = prima
            mia = e["totali"][0] / sum(e["totali"])
            tutto = esito["fatturato"] + (esito["stima"] or 0)
            esito["acconto"] = {"come": a, "totali": [tutto * mia, tutto * (1 - mia)]}
        return esito
    esito["kwh"] = {"mio": kwh["mio"] + kwh["auto_mio"], "altro": kwh["altro"] + kwh["auto_altro"], "pompa": kwh["pompa"]}
    esito["conto"] = ripartisci(esito["kwh"], parti["mq"], parti["abitanti"], costo=esito["fatturato"] + (esito["stima"] or 0))
    return esito


def termopompa(c):
    """Come si divide la termopompa, anno per anno: l'acqua calda del boiler per persone, il riscaldamento per metri quadri. L'anno senza foglio è provvisorio."""
    base = {r["anno"]: json.loads(r["dati"]) for r in c.execute("SELECT anno, dati FROM casa_energia ORDER BY periodo")}
    conti = [(a, e["kwh"]["pompa"], e["parti"], base[a]["abitanti"], base[a]["mq"], False) for a, e in sorted(energia(c).items())]
    parti = json.loads(db.leggi_impostazione(c, "casa_parti", "{}"))
    if conti:
        for a in range(conti[-1][0] + 1, date.today().year + 1):
            if (x := in_corso(c, a))["conto"]:
                conti.append((a, x["kwh"]["pompa"], x["conto"]["parti"], parti["abitanti"], parti["mq"], True))
    esito = []
    for a, kwh, p, abitanti, mq, provvisorio in conti:
        acqua, caldo = ([x[k] for x in p] for k in ("acqua calda", "riscaldamento"))
        if kwh and sum(acqua + caldo):
            prezzo = sum(acqua + caldo) / kwh
            esito.append({"anno": a, "provvisorio": provvisorio, "kwh": kwh, "prezzo": prezzo, "kwh_acqua": sum(acqua) / prezzo, "kwh_caldo": sum(caldo) / prezzo, "acqua": acqua, "caldo": caldo, "abitanti": abitanti, "mq": mq})
    return esito


def nomi_contatori(io, altro):
    return {k: n + {"mio": f" di {io}", "altro": f" di {altro}"}.get(k.removeprefix("auto_"), "") if io else n for k, n in CONTATORI.items()}


def altra_divisione(voci, conto):
    """Le quote dell'energia nel foglio delle spese, quando sono diverse da quelle del foglio dei consumi per la stessa somma."""
    luce = [v for v in voci if v["genere"] == "Energia elettrica"]
    quote = [sum(v[k] for v in luce) for k in ("mia", "sua")]
    return quote if conto and abs(sum(v["importo"] for v in luce) - conto["costo"] * 100) < 100 and abs(quote[0] - conto["totali"][0] * 100) > 100 else None


def in_comune(v):
    """Una spesa di tutti e due, o un'entrata. Restano fuori i prestiti e i lavori che paga uno solo."""
    return not v["gruppo"] and (bool(v["mia"]) == bool(v["sua"]))


def condivisi(c):
    """Tutto e solo quello che può vedere chi abita nell'altro appartamento: ogni campo è scelto qui, uno per uno.

    Fuori: prestito e saldo, chi ha pagato, note, numeri di polizza e di fattura, nomi dei file, documenti, errori trovati nei fogli, contatori di Home Assistant."""
    parti = json.loads(db.leggi_impostazione(c, "casa_parti", "{}"))
    if not parti:
        return {}
    io, altro, conti, ora = parti["io"], parti["altro"], energia(c), date.today().year
    voci, nomi = [v for v in registro(c)[0] if v["anno"] and in_comune(v)], nomi_contatori(parti["io"], parti["altro"])
    con_letture = {int(r[0]) for r in c.execute("SELECT DISTINCT substr(mese,1,4) FROM casa_lettura")}
    anni = sorted({ora, *conti, *con_letture, *(v["anno"] for v in voci)}, reverse=True)
    esito = {"io": io, "altro": altro, "quota": quota(c), "anno_regola": parti.get("anno"), "anni": anni, "energia": {}, "corso": {}, "letture": {}, "spese": {}, "regole": regole(voci)}
    for a in anni:
        l, sue = letture(c, a), [v for v in voci if v["anno"] == a]
        esito["letture"][a] = {"mio": l["mio"], "auto_mio": l["auto_mio"], "altro": l["altro"], "auto_altro": l["auto_altro"], "pompa": l["pompa"], "sole": l["sole"]}
        esito["spese"][a] = [{k: v[k] for k in ("genere", "importo", "mia", "sua")} | {"nome": NUMERO.sub("", v["nome"]).strip() or v["genere"]} for v in sue]
        if e := conti.get(a):
            esito["energia"][a] = {k: e[k] for k in ("totali", "parti", "costo", "comprati")} | {"senza_mio": not e["kwh"]["mio"], "da_confermare": bool(e["corretto"] or altra_divisione(sue, e)), "prima": e["foglio"], "stimati": e["stimati"]}
        elif a == ora or a in con_letture:
            x = in_corso(c, a)
            esito["corso"][a] = {"mancano": [nomi[k] for k in x["mancano"]], "fatturato": x["fatturato"], "stima": x["stima"], "conto": x["conto"] and {k: x["conto"][k] for k in ("totali", "parti")}, "acconto": x["acconto"], "stima_kwh": x["stima_kwh"]}
    return json.loads(json.dumps(esito, ensure_ascii=False))


def divise(c, anno):
    """Le spese in comune dell'anno che stanno già nell'archivio, con la propria parte se è scritta."""
    suo = json.loads(db.leggi_impostazione(c, "casa_parti", "{}")).get("altro", "")
    def di_casa(d):
        return d["area"] == "Casa" or d["categoria"] == "Casa e responsabilità civile" or (d["area"] == persone.FUORI and suo and suo in d["persone"] + (d["categoria"] or ""))
    return [d for d in c.execute("SELECT * FROM documento WHERE importo_cent IS NOT NULL AND stato IN ('archiviato','mancante') AND (quota_cent IS NOT NULL OR divisa=1 OR paga_altro=1) ORDER BY data DESC")
            if costi.anno(d, True) == anno and di_casa(d)]


def scostamenti(c, voci):
    """{id del documento: voce} quando la propria parte scritta nel documento non è quella del foglio. Si abbina per importo, solo se la voce è una sola."""
    esito = {}
    for d in c.execute("SELECT * FROM documento WHERE quota_cent IS NOT NULL AND importo_cent>0 AND stato IN ('archiviato','mancante')"):
        a = costi.anno(d, True)
        uguali = [v for v in voci if (v["mia"] or v["sua"]) and abs((p := com_era(v))["importo"] - d["importo_cent"]) <= 5 and p["anno"] and a and abs(p["anno"] - a) <= 1]
        uguali = [v for v in uguali if com_era(v)["anno"] == a] or uguali
        if len(uguali) == 1 and abs(uguali[0]["mia"] - d["quota_cent"]) > 100:
            esito[d["id"]] = uguali[0] | {"documento": d["id"], "titolo": d["titolo"], "quota": d["quota_cent"]}
    return esito


def _codici(t):
    """I numeri di fattura in un testo, senza segni: almeno cinque caratteri e una cifra."""
    return {k for x in re.findall(r"[\w./-]*\d[\w./-]*", str(t or "")) if len(k := re.sub(r"[\W_]", "", x).lower()) >= 5}


def _con_nome(d, v):
    """Un numero di fattura corto, come 12.34, da solo non basta: nella riga del foglio e nella fattura deve esserci anche lo stesso fornitore."""
    n = re.match(r"\s*(\d[\d./]{2,}) - (\w{4,})", v["rif"] or "")
    return bool(n) and d["tipo"] == "Fattura" and n[2].lower() in (d["mittente"] or "").lower() and re.search(rf"(?<![\d./]){re.escape(n[1])}(?![\d/]|\.\d)", f"{d['riferimento']} {d['titolo']}") is not None


def documenti_di(c, voci):
    """{id della voce: documenti in archivio che la provano}, le fatture per prime. Per numero di fattura, oppure per importo con la stessa data o lo stesso anno."""
    docs = [(d, costi.anno(d, True), _codici(f"{d['riferimento']} {d['titolo']} {d['riassunto']}")) for d in c.execute(
        "SELECT * FROM documento WHERE stato IN ('archiviato','mancante') AND (area IN ('Casa',?) OR categoria='Casa e responsabilità civile') ORDER BY tipo<>'Fattura', data, id", (persone.FUORI,))]
    giorni = lambda a, b: abs((date.fromisoformat(a) - date.fromisoformat(b)).days) if a and b else 9999
    esito, chi, righe = {}, compratore(c), [(r["anno"], _codici(r["rif"])) for r in c.execute("SELECT anno, rif FROM casa_voce")]
    for v in map(com_era, voci):
        if v["id"] < 0:  # le note di credito dello stesso anno
            esito[v["id"]] = [d for d, _, _ in docs if d["importo_cent"] is not None and chi and chi in (d["mittente"] or "").lower() and d["data"] and _anno_venduta(d["data"]) == v["anno"]]
            continue
        miei = _codici(v["rif"]) if v["genere"] != "Assicurazione stabile" else set()  # lì c'è il numero di polizza, uguale ogni anno
        per_numero = [d for d, a, k in docs if d["importo_cent"] is not None and miei & k and a and v["anno"] and (a == v["anno"] or abs(a - v["anno"]) == 1 and not any(a == b and r & miei & k for b, r in righe))]  # un numero ricopiato per sbaglio: vale la riga del suo anno
        per_importo = [d for d, a, _ in docs if d["importo_cent"] is not None and abs(d["importo_cent"] - v["importo"]) <= 5 and (a == v["anno"] or giorni(d["data"], v["data"]) <= 60)]
        esito[v["id"]] = list({d["id"]: d for d in per_numero + per_importo + [d for d, a, _ in docs if a == v["anno"] and _con_nome(d, v)]}.values())
        if not (v["mia"] or v["sua"]) and "energie rinnovabili" in v["nome"].lower():  # l'energia venduta scritta nel foglio in una riga sola
            esito[v["id"]] += [d for d, _, _ in docs if d["importo_cent"] is not None and chi and chi in (d["mittente"] or "").lower() and d["data"] and _anno_venduta(d["data"]) == v["anno"] and d not in esito[v["id"]]]
        if v["genere"] == "Energia elettrica":
            visti = {d["id"] for d in esito[v["id"]]}
            sue = {f["id"] for f in bollette(c, v["anno"])} - visti
            esito[v["id"]] += [d for d, _, _ in docs if d["id"] in sue]
    return esito


def ai_cinque(cent):
    """Arrotonda ai 5 centesimi come nei fogli, a metà verso l'alto. Il millesimo copre gli errori dei decimali."""
    return int(cent / 5 + .501) * 5


def da_dividere(c):
    """Fatture in comune, dall'anno scorso in poi, che oggi contano per intero: con la parte proposta, o il motivo per cui non c'è ancora.

    L'energia aspetta il foglio dell'anno, senza niente da confermare. Le altre seguono la regola dell'ultimo foglio, se è una sola."""
    parti, nostro, x = json.loads(db.leggi_impostazione(c, "casa_parti", "{}")), persone.nostro(c), condivisi(c)
    if not parti:
        return []
    comuni = [v for v in registro(c, True)[0] if in_comune(v) and v["mia"]]
    nel_foglio = {d["id"]: v for v, trovati in zip(comuni, documenti_di(c, comuni).values()) for d in trovati if d["importo_cent"] is not None and abs(d["importo_cent"] - com_era(v)["importo"]) <= 5}
    dal, luce, esito = date.today().year - 1, {}, []
    for a in range(dal, dal + 3):
        luce |= {f["id"]: a for f in bollette(c, a)}
    for d in c.execute("SELECT * FROM documento WHERE tipo='Fattura' AND importo_cent>0 AND quota_cent IS NULL AND (quota_mano=0 AND paga_altro=0 OR paga_altro=1 AND lower(paga_nome) LIKE ?) AND stato IN ('archiviato','mancante') ORDER BY data DESC, id", (f"{parti['altro'].lower()}%",)):
        a = costi.anno(d, True)
        if not a or a < dal and d["id"] not in nel_foglio or not nostro(d) or costi.conta(d) == "no":
            continue
        quota, perche = None, ""
        if v := nel_foglio.get(d["id"]):
            esito.append({"id": d["id"], "titolo": d["titolo"], "data": d["data"], "importo": d["importo_cent"], "valuta": d["valuta"], "paga": d["paga_nome"] if d["paga_altro"] else "", "parte": min(v["mia"], d["importo_cent"]), "perche": f"come nel foglio delle spese divise del {v['anno']}"})
            continue
        if d["id"] in luce:
            e = x["energia"].get(str(a))
            if e and not e["da_confermare"] and sum(e["totali"]):
                quota, perche = e["totali"][0] / sum(e["totali"]), f"come nel foglio dell'energia {a}"
            else:
                perche = f"la divisione dell'energia {a} è da confermare" if e else f"manca il foglio dell'energia {a}"
        elif genere := next((g for g, m in COMUNI if re.search(m, d["titolo"], re.I)), None):
            per = x["regole"].get(genere, {})
            ultimo = max((k for k in per if int(k) <= a), default=None)
            if ultimo and len(per[ultimo]) == 1:
                quota, perche = per[ultimo][0] / 100, f"{per[ultimo][0]}%, la regola del {ultimo}"
            else:
                perche = "la regola non è una sola: scrivi tu la parte nel documento"
        else:
            continue
        esito.append({"id": d["id"], "titolo": d["titolo"], "data": d["data"], "importo": d["importo_cent"], "valuta": d["valuta"], "paga": d["paga_nome"] if d["paga_altro"] else "", "parte": None if quota is None else ai_cinque(d["importo_cent"] * quota), "perche": perche})
    return esito


def metti_parte(c, id_, parte):
    """Scrive la parte proposta, solo se è ancora quella che si vedeva."""
    diverso = scostamenti(c, registro(c)[0]).get(id_)
    if not (diverso and diverso["mia"] == parte) and not any(p["id"] == id_ and p["parte"] == parte for p in da_dividere(c)):
        raise Rifiutato("La proposta è cambiata: ricarica la pagina e riprova")
    d = c.execute("SELECT * FROM documento WHERE id=?", (id_,)).fetchone()
    costi.spartisci(c, d, parte, bool(d["paga_altro"]), d["paga_nome"])


# ---------- Home Assistant, attraverso il programma sul PC ----------
def fonti(c):
    return json.loads(db.leggi_impostazione(c, "casa_fonti", "{}"))


def ricevi_statistiche(c, dati):
    """Il PC manda l'elenco dei contatori di energia; il portale risponde quali servono e a che cosa."""
    try:
        elenco = [{"id": str(x["id"])[:200], "nome": str(x.get("nome") or x["id"])[:120]} for x in dati["elenco"][:500]]
    except (KeyError, TypeError):
        raise Rifiutato("L'elenco dei contatori non è valido") from None
    f = fonti(c) | {"elenco": elenco, "visto": db.iso(), "errore": ""}
    with db.insieme(c):
        db.scrivi_impostazione(c, "casa_fonti", json.dumps(f, ensure_ascii=False))
        _segna_giro(c, "home_assistant", rinnova=False, collegato=True)
    return {"scelte": f.get("scelte", {})}


def segna_errore(c, testo, rinnova=False):
    with db.insieme(c):
        db.scrivi_impostazione(c, "casa_fonti", json.dumps(fonti(c) | {"errore": str(testo)[:200]}, ensure_ascii=False))
        _segna_giro(c, "home_assistant", rinnova=bool(rinnova))


# ---------- i collegamenti: ognuno si mette in pausa, si regola e si toglie dalle impostazioni ----------
FONTI = {"myses": "mySES", "shelly": "Shelly", "home_assistant": "Home Assistant", "wallbox": "Wallbox"}
PROGRAMMI = {"shelly": "Collega Shelly cloud"}  # gli altri si chiamano come la fonte
QUANDO = {1: "Ogni ora", 6: "Ogni 6 ore", 12: "Ogni 12 ore", 24: "Una volta al giorno", 168: "Una volta alla settimana", 720: "Una volta al mese"}
# La prima è la più frequente permessa: mySES è un sito da aprire con la password, Home Assistant può girare su un apparecchio piccolo.
OGNI = {"myses": (24, 168, 720), "shelly": (1, 6, 24), "home_assistant": (1, 6, 24), "wallbox": (6, 12, 24, 168)}
DI_SOLITO = {"myses": 168, "shelly": 1, "home_assistant": 1, "wallbox": 12}
COSA = {"fatture": "Fatture", "consumi": "Consumi"}  # quello che si può scaricare da mySES
AUTO = ("auto_mio", "auto_altro")


def giri(c):
    """{fonte: stato e scelte}: com'è andato l'ultimo giro di ogni collegamento e come l'utente lo ha regolato."""
    g, f = json.loads(db.leggi_impostazione(c, "casa_giri", "{}")), fonti(c)
    vuoto = {"visto": None, "esito": "", "errore": "", "chiesto": None, "acceso": True, "cosa": list(COSA), "contatore": "auto_altro", "rinnova": False, "scollega": False}
    esito = {k: vuoto | {"ogni": DI_SOLITO[k], "nome": n, "programma": PROGRAMMI.get(k, f"Collega {n}")} | g.get(k, {}) for k, n in FONTI.items()}
    esito["home_assistant"] |= {"visto": f.get("visto"), "errore": f.get("errore", "")}
    for x in esito.values():
        x.setdefault("collegato", bool(x["visto"] or x["errore"]))
        x["quando"] = QUANDO[x["ogni"]]
    return esito


def _segna_giro(c, fonte, **k):
    if fonte not in FONTI:
        raise Rifiutato("Questa fonte non esiste")
    with db.insieme(c):  # qui ci sono anche le scelte dell'utente: un giro che finisce adesso non deve coprirle
        g = json.loads(db.leggi_impostazione(c, "casa_giri", "{}"))
        g[fonte] = g.get(fonte, {}) | k
        db.scrivi_impostazione(c, "casa_giri", json.dumps(g, ensure_ascii=False))


def _collegata(c, fonte):
    if fonte not in FONTI:
        raise Rifiutato("Questa fonte non esiste")
    if not (x := giri(c)[fonte])["collegato"]:
        raise Rifiutato(f"{FONTI[fonte]} non è collegato: sul PC apri «{x['programma']}»")
    return x


def chiedi_giro(c, fonte):
    if not _collegata(c, fonte)["acceso"]:
        raise Rifiutato(f"{FONTI[fonte]} è in pausa: riaccendilo nelle impostazioni")
    _segna_giro(c, fonte, chiesto=db.iso())


def regola_giro(c, fonte, acceso, ogni, cosa=(), contatore=""):
    """Le scelte dell'utente su un collegamento. In pausa restano credenziali, dati e scelte."""
    x, nuovo = _collegata(c, fonte), {"acceso": bool(acceso), "ogni": ogni}
    if ogni not in OGNI[fonte]:
        raise Rifiutato("Scegli ogni quanto aggiornare")
    if fonte == "myses":
        if not (cosa := [k for k in COSA if k in cosa]):
            raise Rifiutato("Scegli almeno una cosa da scaricare, oppure metti in pausa il collegamento")
        nuovo["cosa"] = cosa
    if fonte == "wallbox":
        if contatore not in AUTO:
            raise Rifiutato("Scegli di chi è l'auto che si ricarica")
        nuovo["contatore"] = contatore
    if not acceso:
        nuovo["chiesto"] = None
    elif not x["acceso"] or set(nuovo.get("cosa", ())) - set(x["cosa"]):  # si riparte subito solo se c'è qualcosa di nuovo da leggere
        nuovo["chiesto"] = db.iso()
    with db.transazione(c):
        if nuovo.get("contatore", x["contatore"]) != x["contatore"]:  # le ricariche già lette seguono l'auto, con i mesi scelti
            c.execute("UPDATE casa_lettura SET contatore=? WHERE fonte='wallbox'", (contatore,))
        _segna_giro(c, fonte, **nuovo)
        db.annota(c, db.TU, f"cambiato il collegamento «{FONTI[fonte]}»: {'acceso' if acceso else 'in pausa'}")


def collegato(c, fonte, chiedi=False):
    """Il programma sul PC ha una credenziale nuova: il collegamento riparte."""
    with db.insieme(c):
        _segna_giro(c, fonte, collegato=True, acceso=True, rinnova=False, scollega=False, errore="", chiesto=db.iso() if chiedi else None)
        if fonte == "home_assistant":
            db.scrivi_impostazione(c, "casa_fonti", json.dumps(fonti(c) | {"errore": ""}, ensure_ascii=False))
        db.annota(c, db.TU, f"collegato «{FONTI[fonte]}»")


def chiedi_scollega(c, fonte):
    """La credenziale sta sul PC: qui resta la richiesta, e intanto il collegamento non legge più."""
    _collegata(c, fonte)
    with db.insieme(c):
        _segna_giro(c, fonte, scollega=True, chiesto=None)
        db.annota(c, db.TU, f"chiesto di scollegare «{FONTI[fonte]}»")


def scollegato(c, fonte, errore=""):
    """Il PC ha tolto la credenziale e ha controllato che non ci sia più. I dati già letti restano."""
    if errore:
        return esito_giro(c, fonte, errore=errore) if fonte != "home_assistant" else (_segna_giro(c, fonte, scollega=False), segna_errore(c, errore))
    with db.insieme(c):
        _segna_giro(c, fonte, collegato=False, scollega=False, visto=None, esito="", errore="", rinnova=False, chiesto=None)
        if fonte == "home_assistant":
            db.scrivi_impostazione(c, "casa_fonti", json.dumps(fonti(c) | {"visto": None, "errore": ""}, ensure_ascii=False))
        db.annota(c, db.TU, f"scollegato «{FONTI[fonte]}»: la credenziale non è più sul PC")


def da_rinnovare(c):
    """I collegamenti accesi che non leggono più finché l'utente non li collega di nuovo."""
    return [k for k, x in giri(c).items() if x["collegato"] and x["acceso"] and x["rinnova"]]


def per_il_pc(c):
    return {k: {"acceso": x["acceso"] and not x["scollega"], "ogni": x["ogni"], "cosa": x["cosa"], "scollega": x["scollega"]} for k, x in giri(c).items()}


def da_fare(c):
    """I giri chiesti con «Aggiorna ora». Consegnati al PC una volta sola: se poi falliscono non ripartono da soli."""
    chiesti = [k for k, x in giri(c).items() if x["chiesto"]]
    for k in chiesti:
        _segna_giro(c, k, chiesto=None)
    return chiesti


def esito_giro(c, fonte, esito="", errore="", rinnova=False):
    _segna_giro(c, fonte, esito=str(esito)[:300], errore=str(errore)[:300], rinnova=bool(rinnova), chiesto=None, **({"scollega": False} if errore else {"visto": db.iso(), "collegato": True}))


def mesi_wallbox(c):
    """I mesi in cui l'utente ha scelto le ricariche della Wallbox al posto delle altre letture."""
    return json.loads(db.leggi_impostazione(c, "casa_wallbox", "[]"))


def scegli_wallbox(c, mesi):
    ci_sono = {r[0] for r in c.execute("SELECT mese FROM casa_lettura WHERE fonte='wallbox'")}
    db.scrivi_impostazione(c, "casa_wallbox", json.dumps(sorted(ci_sono & set(mesi))))


def ricevi_wallbox(c, dati):
    """Le ricariche dell'auto scelta nelle impostazioni, mese per mese. Non entrano nei conti finché l'utente non lo dice."""
    try:
        mesi = {str(m): float(v) for m, v in dati["mesi"].items()}
    except (KeyError, TypeError, ValueError, AttributeError):
        raise Rifiutato("Le ricariche della Wallbox non sono valide") from None
    with db.transazione(c):
        n = salva_letture(c, giri(c)["wallbox"]["contatore"], mesi, "wallbox")
        esito_giro(c, "wallbox", f"{n} mesi letti.")
    return {"salvate": n}


def confronta_wallbox(c):
    """[(mese, kWh che valgono senza la Wallbox, kWh della Wallbox o None)], dal più nuovo. Un mese senza ricariche si vede come buco: l'auto ferma e i dati persi da qui non si distinguono."""
    suoi, auto = {r["mese"]: r["kwh"] for r in c.execute("SELECT mese, kwh FROM casa_lettura WHERE fonte='wallbox'")}, giri(c)["wallbox"]["contatore"]
    esito, ora = [], date.today().isoformat()[:7]
    for a in range(int(min(suoi)[:4]), int(ora[:4]) + 1) if suoi else ():
        altri = letture(c, a, False)[auto]
        esito += [(m, altri[i], suoi.get(m)) for i in range(12) if min(suoi) <= (m := f"{a}-{i + 1:02d}") <= max(ora, max(suoi))]
    return esito[::-1]


def shelly(c):
    """{dispositivi: [{id, nome, dal, mesi, mancano}], scelte: {dispositivo: contatore}}. Un contatore può avere più dispositivi, uno dopo l'altro: quello rotto tiene i suoi mesi."""
    s = {"dispositivi": [], "scelte": {}} | json.loads(db.leggi_impostazione(c, "casa_shelly", "{}"))
    return s | {"scelte": {v: k for k, v in s["scelte"].items()} if set(s["scelte"]) & set(CONTATORI) else s["scelte"]}


def _salva_shelly(c, s):
    """Riscrive da capo le letture mensili dei dispositivi assegnati: la memoria buona è l'elenco dei dispositivi, che tiene anche i mesi che il contatore ha già cancellato."""
    c.execute("DELETE FROM casa_lettura WHERE fonte='shelly'")
    n, scelti = 0, defaultdict(list)
    for d in s["dispositivi"]:
        if quale := s["scelte"].get(d["id"]):
            scelti[quale].append(d)
    for quale, insieme in scelti.items():
        mesi, mancano = defaultdict(float), defaultdict(int)
        for d in insieme:
            for m, v in d["mesi"].items():
                mesi[m] += v
                mancano[m] += d["mancano"].get(m, 0)
        n += salva_letture(c, quale, mesi, "shelly", mancano)
    db.scrivi_impostazione(c, "casa_shelly", json.dumps(s, ensure_ascii=False))
    return n


def ricevi_shelly(c, dati):
    """Il PC manda i mesi di ogni contatore Shelly trovato. Finché l'utente non dice quale è quale non entrano nei conti."""
    try:
        nuovi = [{"id": str(d["id"])[:40], "nome": str(d["nome"])[:80], "dal": date.fromisoformat(d["dal"]).isoformat(), "mesi": {str(m): float(v) for m, v in d["mesi"].items()},
                  "mancano": {str(m): int(v) for m, v in d["mancano"].items()}} for d in dati["dispositivi"][:20]]
    except (KeyError, TypeError, ValueError, AttributeError):
        raise Rifiutato("Le letture degli Shelly non sono valide") from None
    with db.transazione(c):
        s = shelly(c)
        prima = {d["id"]: d for d in s["dispositivi"]}
        for d in nuovi:  # l'energia passata non torna indietro: un mese già letto non si perde e non cala, nemmeno se il contatore si azzera o il PC perde la sua memoria
            if v := prima.get(d["id"]):
                d["dal"] = min(d["dal"], v["dal"])
                for m, kwh in v["mesi"].items():
                    if kwh * .98 > d["mesi"].get(m, -1):  # tra cloud e contatore c'è uno scarto minimo: lì vale l'ultima lettura
                        d["mesi"][m], d["mancano"][m] = kwh, v["mancano"].get(m, 0)
            prima[d["id"]] = d
        s["dispositivi"] = [prima[k] for k in sorted(prima)]
        n = _salva_shelly(c, s)
        detto = str(dati.get("esito") or "")[:200]
        esito_giro(c, "shelly", detto or (f"{n} letture mensili aggiornate." if s["scelte"] else "Scegli qui sotto quale contatore è quale."))
        if e := dati.get("errore"):
            _segna_giro(c, "shelly", errore=str(e)[:300], rinnova=bool(dati.get("rinnova")))
    return {"salvate": n}


def scegli_shelly(c, scelte):
    with db.transazione(c):
        s = shelly(c)
        noti = {d["id"] for d in s["dispositivi"]}
        _salva_shelly(c, s | {"scelte": {k: v for k, v in scelte.items() if k in noti and v in CONTATORI}})


PROPOSTE = [("auto_mio", "auto", "sopra"), ("auto_altro", "auto", "sotto"), ("mio", "", "sopra"), ("altro", "", "sotto"), ("pompa", "", "pompa")]


def proponi(elenco):
    """{contatore: sensore} dai nomi, solo quando il candidato è uno. È una proposta: decide l'utente."""
    esito = {}
    for chi, prima, poi in PROPOSTE:
        buoni = []
        for x in elenco:
            n = f"{x['nome']} {x['id']}".lower()
            if poi in n and ("auto" in n) == bool(prima) and not re.search(r"\bfase\b|phase|return|restitu|immess|_[abc]_|costo|cost\b", n):
                buoni.append(x["id"])
        if len(buoni) == 1:
            esito[chi] = buoni[0]
    return {k: v for k, v in esito.items() if list(esito.values()).count(v) == 1}


def proposte(c):
    """Le scelte preparate da confermare: {"shelly": {dispositivo: contatore}, "home_assistant": {contatore: sensore}}."""
    return {"shelly": {}, "home_assistant": {}} | json.loads(db.leggi_impostazione(c, "casa_proposte", "{}"))


def ricevi_proposte(c, dati):
    """Una proposta non entra nei conti: compare già scelta nella pagina, e vale solo quando l'utente la salva."""
    try:
        p = {k: {str(a)[:200]: str(b)[:200] for a, b in dati[k].items()} for k in ("shelly", "home_assistant") if k in dati}
    except (AttributeError, TypeError):
        raise Rifiutato("La proposta non è valida") from None
    if set(p.get("shelly", {}).values()) - set(CONTATORI) or {k.removesuffix("+") for k in p.get("home_assistant", {})} - set(CONTATORI):
        raise Rifiutato("La proposta nomina un contatore che non esiste")
    db.scrivi_impostazione(c, "casa_proposte", json.dumps(proposte(c) | p, ensure_ascii=False))


def scegli_fonti(c, scelte):
    f = fonti(c)
    noti = {x["id"] for x in f.get("elenco", [])}
    pulite = {k: v for k, v in scelte.items() if k.removesuffix("+") in CONTATORI and v}  # «sole+» è il contatore che ha preso il posto di «sole»
    if set(pulite.values()) - noti or len(set(pulite.values())) < len(pulite):
        raise Rifiutato("Ogni contatore di Home Assistant può stare in una riga sola")
    for k in f.get("scelte", {}).keys() | pulite.keys():
        if pulite.get(k) != f.get("scelte", {}).get(k):  # le letture prese dal contatore sbagliato non devono restare
            c.execute("DELETE FROM casa_lettura WHERE contatore=? AND fonte='casa'", (k.removesuffix("+"),))
    db.scrivi_impostazione(c, "casa_fonti", json.dumps(f | {"scelte": pulite}, ensure_ascii=False))
