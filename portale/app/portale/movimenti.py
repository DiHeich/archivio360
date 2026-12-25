"""Movimenti di carte e conti. Entrano da un file esportato o da un estratto conto già in archivio: mai da un accesso alla banca."""
import csv
import hashlib
import io
import json
import re
import xml.etree.ElementTree as ET
import zipfile
from collections import Counter, defaultdict
from datetime import date, datetime
from statistics import median

import openpyxl

from . import acquisti, db, fissi
from .archivio import Rifiutato

NOMI = {
    "data": ("data transazione", "data acquisto", "data operazione", "data contabile", "data", "transaktionsdatum", "einkaufsdatum", "buchungsdatum", "kaufdatum", "datum", "transaction date",
             "booking date", "date", "date de transaction", "date comptable", "valutadatum"),
    "descrizione": ("descrizione", "esercente", "testo contabile", "dettagli", "beneficiario", "beschreibung", "händler", "buchungstext", "avisierungstext", "text", "description", "merchant", "details",
                    "libellé", "texte", "testo", "nome"),
    "importo": ("importo", "importo in chf", "betrag", "betrag chf", "betrag in chf", "amount", "amount in chf", "montant"),
    "addebito": ("addebito", "addebiti", "addebito in chf", "belastung", "belastung in chf", "lastschrift", "lastschrift in chf", "debit", "débit"),
    "accredito": ("accredito", "accrediti", "accredito in chf", "gutschrift", "gutschrift in chf", "credit", "crédit"),
    "valuta": ("valuta", "moneta", "währung", "currency", "monnaie", "devise"),
    "verso": ("type", "tipo", "dare/avere", "debit/credit", "credit/debit", "soll/haben"),
    "ordine": ("tipo di ordine", "auftragsart"),
}
VERSO = {"debit": 1, "dbit": 1, "addebito": 1, "belastung": 1, "lastschrift": 1, "dare": 1, "soll": 1, "débit": 1,
         "credit": -1, "crdt": -1, "accredito": -1, "gutschrift": -1, "avere": -1, "haben": -1, "crédit": -1}


def _giorno(t):
    t = (t or "").strip()[:19]
    for f in ("%Y-%m-%d", "%d.%m.%Y", "%d.%m.%y", "%d/%m/%Y", "%d-%m-%Y", "%Y/%m/%d", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M:%S", "%d.%m.%Y %H:%M:%S", "%d.%m.%Y %H:%M"):
        try:
            return datetime.strptime(t, f).date().isoformat()
        except ValueError:
            pass
    return None


def _cent(t):
    t = re.sub(r"['’\s\u00a0]|[A-Z]{3}", "", (t or "").replace("−", "-"))
    if "," in t:
        t = t.replace(".", "").replace(",", ".") if t.rfind(",") > t.rfind(".") else t.replace(",", "")
    if not re.fullmatch(r"[+-]?\d+(\.\d+)?", t):
        return None
    return round(float(t) * 100)


def _colonna(testa, nomi):
    """Prima il nome esatto, poi un'intestazione che comincia così: 'Importo (CHF)', 'Data operazione'."""
    return next((testa.index(n) for n in nomi if n in testa), next((i for n in nomi for i, t in enumerate(testa) if re.match(rf"{re.escape(n)}\b", t)), None))


def _excel(dati):
    try:
        foglio = openpyxl.load_workbook(io.BytesIO(dati), read_only=True, data_only=True).worksheets[0]
        return [["" if v is None else v.strftime("%Y-%m-%d") if isinstance(v, date) else f"{v:.2f}" if isinstance(v, float) else str(v) for v in r]
                for r in foglio.iter_rows(max_row=50000, values_only=True)]
    except (ValueError, KeyError, OSError, IndexError, zipfile.BadZipFile):
        raise Rifiutato("Il file Excel non si apre") from None


def _camt(dati):
    """camt.053 e camt.052, il formato standard degli estratti conto svizzeri."""
    if b"<!DOCTYPE" in dati or b"<!ENTITY" in dati:
        raise Rifiutato("Questo file XML non è un estratto conto")
    try:
        radice = ET.fromstring(dati)
    except ET.ParseError:
        raise Rifiutato("Il file XML non si apre") from None
    testo = lambda e, via: ((e.findtext(via) if e is not None else None) or "").strip()
    esito = []
    for n in radice.iterfind(".//{*}Ntry"):
        g = _giorno((testo(n, "{*}BookgDt/{*}Dt") or testo(n, "{*}BookgDt/{*}DtTm") or testo(n, "{*}ValDt/{*}Dt"))[:10])
        dettagli = n.findall("{*}NtryDtls/{*}TxDtls")
        parti = dettagli if len(dettagli) > 1 and all(testo(t, "{*}Amt") for t in dettagli) else [n]
        for t in parti:
            importo, d = t.find("{*}Amt"), t if t is not n else (dettagli[0] if dettagli else n)
            uscita = (testo(t, "{*}CdtDbtInd") or testo(n, "{*}CdtDbtInd")) == "DBIT"
            chi = "Cdtr" if uscita else "Dbtr"
            nome = testo(d, f"{{*}}RltdPties/{{*}}{chi}/{{*}}Pty/{{*}}Nm") or testo(d, f"{{*}}RltdPties/{{*}}{chi}/{{*}}Nm") or testo(n, "{*}AddtlNtryInf") or testo(d, "{*}RmtInf/{*}Ustrd")
            cent = _cent(importo.text) if importo is not None else None
            if g and cent is not None:
                esito.append([g, " ".join(nome.split()) or "Senza descrizione", cent if uscita else -cent, importo.get("Ccy", "CHF")])
    if not esito:
        raise Rifiutato("In questo file XML non ci sono movimenti")
    return esito


def leggi(dati: bytes):
    """[(data, descrizione, centesimi spesi, valuta)] da CSV, Excel o camt.053."""
    return esamina(dati)[0]


def esamina(dati: bytes):
    """(movimenti, chiaro). Con una sola colonna di importi il file non dice quali sono uscite: il verso è solo probabile."""
    if dati.startswith(b"PK"):
        return _tabelle([_excel(dati)])
    if dati.lstrip(b"\xef\xbb\xbf \r\n\t").startswith(b"<"):
        return _camt(dati), True
    try:
        testo = dati.decode("utf-8-sig")
    except UnicodeDecodeError:
        testo = dati.decode("utf-16" if dati[:2] in (b"\xff\xfe", b"\xfe\xff") else "cp1252", "replace")
    return _tabelle(list(csv.reader(io.StringIO(testo), delimiter=sep)) for sep in (";", ",", "\t"))


def _tabelle(tabelle):
    """Riconosce da sé intestazione, colonne e segno."""
    for righe in tabelle:
        for i, r in enumerate(righe[:40]):
            testa = [x.strip().casefold() for x in r]
            col = {k: _colonna(testa, nomi) for k, nomi in NOMI.items()}
            if col["data"] is None or col["descrizione"] is None or (col["importo"] is None and col["addebito"] is None):
                continue
            prendi = lambda r, k: r[col[k]].strip() if col[k] is not None and col[k] < len(r) else ""
            esito, segni, versi = [], Counter(), []
            for x in righe[i + 1:]:
                g, testo_ = _giorno(prendi(x, "data")), " ".join(prendi(x, "descrizione").split())
                if not g or not testo_:
                    continue
                if col["importo"] is not None:
                    n = _cent(prendi(x, "importo"))
                    if n is None:
                        continue
                    segni[n < 0] += 1
                    versi.append(VERSO.get(prendi(x, "verso").casefold()))
                else:
                    a, b = _cent(prendi(x, "addebito")), _cent(prendi(x, "accredito"))
                    if a is None and b is None:
                        continue
                    n = abs(a) if a else -abs(b or 0)
                if re.match(r"giroconto|kontoübertrag", prendi(x, "ordine"), re.I):  # il testo dice solo a che cosa serve
                    testo_ = f"Giroconto: {testo_}"
                v = prendi(x, "valuta").upper()
                esito.append([g, testo_, n, v if re.fullmatch("[A-Z]{3}", v) else "CHF"])
            if versi and all(versi) and not segni[True]:  # il file dice riga per riga se è un addebito o un accredito
                return [[g, t, n * s, v] for (g, t, n, v), s in zip(esito, versi)], True
            if col["importo"] is not None and segni[True] > segni[False]:
                esito = [[g, t, -n, v] for g, t, n, v in esito]  # le banche scrivono le uscite in negativo, le carte in positivo
            if esito:
                return esito, col["importo"] is None
    raise Rifiutato("Non riconosco questo file. Servono le colonne data, descrizione e importo")


def nascondi_numeri(t):
    """I numeri di carta e gli IBAN non servono all'analisi e non si conservano."""
    t = re.sub(r"\b[A-Z]{2}\d{2}(?: ?[A-Z0-9]{4}){3,7}(?: ?[A-Z0-9]{1,3})?\b", "[conto]", t)
    return re.sub(r"(?<!\w)(?:[\dXx*]{4}[ -]?){3}(?:[\dXx*]{4}[ -]?)?(\d{1,4})\b", lambda x: f"[carta {re.sub(r'[ -]', '', x[0])[-4:]}]", t)


def esercente(t):
    """'PAYPAL *SPOTIFY 35314369001' -> 'spotify'"""
    t = re.sub(r"\[(?:conto|carta[^\]]*)\]", " ", acquisti.TERMINALE.sub("", acquisti.pulito(t)).casefold())
    t = re.sub(r"^.*?(?:paypal|sumup|twint|zettle|stripe)\s*[*,:]\s*", "", t)
    parole = [p for p in re.findall(r"[^\W\d_]{2,}", re.sub(r"\.(com|ch|net|it|de)\b", " ", t))
              if p not in {"sa", "ag", "gmbh", "sagl", "srl", "acquisto", "carta", "pagamento", "einkauf", "lastschrift", "addebito", "ordine", "permanente", "lsv", "ebill"}]
    return " ".join(parole[:2])


# Lo stesso conto arriva con nomi diversi dal file e dall'estratto in PDF.
CONTI = (("bancastato risparmio", "BancaStato risparmio"), ("cembra", "Cembra"), ("viseca", "Visa One"), ("visa one", "Visa One"), ("bancastato", "BancaStato"), ("banca stato", "BancaStato"),
         ("banca dello stato del cantone ticino", "BancaStato"))
# La fattura della carta pagata dal conto è già contata nei movimenti della carta. Un leasing o un credito invece è una spesa.
CARTA = re.compile(r"\b(cembra|viseca|swisscard|carta di credito|kreditkarte|cornèr ?card|cornercard)\b(?!.*\b(leasing|credito|kredit|prestito)\b)", re.I)


ATTESA = "movimenti_in_attesa"


def metti_in_attesa(c, conto, persona, righe):
    """Il file aspetta una conferma sul verso. I numeri di carta spariscono già qui."""
    if not (conto or "").strip():
        raise Rifiutato("Scrivi il nome della carta o del conto")
    db.scrivi_impostazione(c, ATTESA, json.dumps({"conto": conto, "persona": persona, "righe": [[g, nascondi_numeri(t)[:300], n, v] for g, t, n, v in righe]}, ensure_ascii=False))


def in_attesa(c):
    return json.loads(db.leggi_impostazione(c, ATTESA, "null"))


def decidi(c, scelta):
    x = in_attesa(c)
    if not x:
        raise Rifiutato("Non c'è nessun file da confermare: caricalo di nuovo")
    if scelta not in ("giusto", "scambia", "annulla"):
        raise Rifiutato("Scelta non valida")
    n = 0 if scelta == "annulla" else importa(c, x["conto"], x["persona"], [(g, t, -n if scelta == "scambia" else n, v) for g, t, n, v in x["righe"]])
    db.scrivi_impostazione(c, ATTESA, "null")
    return n


def importa(c, conto, persona, righe, documento=None):
    """Aggiunge solo i movimenti nuovi: rimandare lo stesso periodo non crea doppioni."""
    conto = " ".join((conto or "").split())[:60]
    if not conto:
        raise Rifiutato("Scrivi il nome della carta o del conto")
    conto = next((n for k, n in CONTI if k in conto.casefold()), conto)
    c.execute("INSERT INTO conto(nome,persona) VALUES(?,?) ON CONFLICT(nome) DO UPDATE SET persona=CASE WHEN excluded.persona='' THEN persona ELSE excluded.persona END",
              (conto, fissi._persona(c, " ".join((persona or "").split())[:60])))
    n = c.execute("SELECT id FROM conto WHERE nome=?", (conto,)).fetchone()[0]
    visti, nuovi = Counter(), 0
    with db.transazione(c):
        for g, testo, cent, valuta in righe:
            testo = nascondi_numeri(testo)[:300]
            base = (g, cent, valuta)  # senza il testo, che cambia tra il file e il PDF dello stesso periodo
            visti[base] += 1
            segno = hashlib.sha256(repr((n, base, visti[base])).encode()).hexdigest()
            nuovi += c.execute("INSERT OR IGNORE INTO movimento(conto,data,descrizione,esercente,importo_cent,valuta,impronta,documento) VALUES(?,?,?,?,?,?,?,?)",
                               (n, g, testo, "" if CARTA.search(testo) or acquisti.COSTI_CARTA.search(testo) or acquisti.MUTUO.search(testo) else esercente(testo), cent, valuta, segno, documento)).rowcount
    acquisti.collega(c)
    return nuovi


PERIODI = ((1, 26, 35, 3), (2, 55, 67, 3), (3, 82, 100, 3), (6, 170, 195, 2), (12, 350, 380, 2))


def _ricorre(gruppo, scarto):
    """Mesi tra un pagamento e l'altro se sono regolari, altrimenti None."""
    giorni = sorted({m["data"] for m in gruppo})
    if len(giorni) < 2:
        return None
    m = median(x["importo_cent"] for x in gruppo)
    if any(abs(x["importo_cent"] - m) > m * scarto for x in gruppo):
        return None
    passi = [(date.fromisoformat(b) - date.fromisoformat(a)).days for a, b in zip(giorni, giorni[1:])]
    for mesi, lo, hi, minimo in PERIODI:
        if len(giorni) >= minimo and lo <= median(passi) <= hi and sum(lo - 4 <= p <= hi + 4 for p in passi) >= 0.8 * len(passi):
            return mesi
    return None


def _gruppi(mov):
    """Un solo abbonamento può cambiare prezzo; più abbonamenti dello stesso esercente si separano per importo."""
    if len({m["data"] for m in mov}) == len(mov) and (o := _ricorre(mov, 0.35)):
        return [(mov, o)]
    g = []
    for m in sorted(mov, key=lambda m: m["importo_cent"]):
        if g and m["importo_cent"] <= g[-1][0]["importo_cent"] * 1.1:
            g[-1].append(m)
        else:
            g.append([m])
    return [(x, o) for x in g if (o := _ricorre(x, 0.1))]


def ricorrenti(c):
    """Collega i pagamenti regolari alle voci esistenti e crea quelle che mancano."""
    ultimo = dict(c.execute("SELECT conto, max(data) FROM movimento GROUP BY conto").fetchall())
    per = defaultdict(list)
    for m in c.execute("SELECT m.*, k.persona FROM movimento m JOIN conto k ON k.id=m.conto WHERE m.importo_cent>0 AND m.esercente<>'' AND coalesce(m.esito,'') NOT IN ('giro','carta','contanti','ipoteca','prestito') ORDER BY m.data"):
        per[(m["conto"], m["esercente"], m["valuta"])].append(m)
    nuove, recente = 0, {}  # {voce: data dell'ultimo pagamento visto}: dopo un cambio di prezzo i gruppi sono due, e vale quello più recente
    for (conto, chi, valuta), mov in per.items():
        for gruppo, ogni in _gruppi(mov):
            if len(gruppo) < 3 and len(gruppo) < len(mov):  # due acquisti uguali tra tanti diversi non sono un abbonamento
                continue
            u = max(gruppo, key=lambda m: m["data"])
            vivo = (date.fromisoformat(ultimo[conto]) - date.fromisoformat(u["data"])).days <= ogni * 46
            v = _voce(c, gruppo, ogni, chi)
            if v is None:
                if not vivo:
                    continue
                n = fissi.aggiungi(c, {"tipo": "Altro costo fisso", "nome": chi.capitalize(), "fornitore": chi.capitalize(), "persona": fissi._persona(c, u["persona"]),
                                       "importo_cent": u["importo_cent"], "valuta": valuta, "ogni": ogni}, "movimenti", esercente=chi)
                nuove += 1
            else:
                n = v["id"]
                if v["stato"] != "eliminato" and v["origine"] == "movimenti" and "importo_cent" not in v["toccati"] and u["data"] > recente.get(n, "") and (v["importo_cent"], v["ogni"]) != (u["importo_cent"], ogni):
                    fissi._scrivi(c, n, {"importo_cent": u["importo_cent"], "ogni": ogni})
            recente[n] = max(u["data"], recente.get(n, ""))
            c.executemany("UPDATE movimento SET fisso=? WHERE id=? AND fisso IS NOT ?", [(n, m["id"], n) for m in gruppo])
    return nuove


def _voce(c, gruppo, ogni, chi):
    """La voce a cui appartengono questi pagamenti, anche se il proprietario l'ha eliminata."""
    gia = Counter(m["fisso"] for m in gruppo if m["fisso"])
    if gia:
        return c.execute("SELECT * FROM fisso WHERE id=?", (gia.most_common(1)[0][0],)).fetchone()
    anno = median(m["importo_cent"] for m in gruppo) * 12 / ogni
    vicino = lambda r, s: fissi.annuo(r) is not None and abs(fissi.annuo(r) - anno) <= anno * s
    stessi = [r for r in c.execute("SELECT * FROM fisso WHERE esercente=?", (chi,)) if vicino(r, 0.35)]
    if stessi:
        return stessi[0]
    k = fissi.chiave(chi)
    candidati = [r for r in c.execute("SELECT * FROM fisso WHERE origine<>'movimenti' AND stato<>'finito'") if k and fissi.chiave(r["fornitore"]) == k and vicino(r, 0.35)]
    return min(candidati, key=lambda r: abs(fissi.annuo(r) - anno)) if candidati else None


def da_capire(c):
    """Voci nate dai movimenti a cui manca ancora un tipo."""
    return [{"id": r["id"], "esercente": r["esercente"], "importo": r["importo_cent"] / 100, "valuta": r["valuta"], "ogni": r["ogni"],
             "esempi": [x[0] for x in c.execute("SELECT DISTINCT descrizione FROM movimento WHERE fisso=? LIMIT 3", (r["id"],))]}
            for r in c.execute("SELECT * FROM fisso WHERE origine='movimenti' AND stato='attivo' AND capito=0 AND controllato=0")]


def capito(c, n, tipo, nome):
    r = fissi.prendi(c, n)
    k = {"capito": 1}
    if tipo in fissi.TIPI and not r["controllato"]:
        k["tipo"] = tipo
        if nome := fissi._testo(nome, 60):
            k |= {"nome": nome, "fornitore": nome}
    fissi._scrivi(c, n, k)


def per_esercente(c, anno):
    return c.execute("""SELECT esercente, valuta, sum(importo_cent) totale, count(*) quanti, max(fisso) fisso FROM movimento
                        WHERE importo_cent>0 AND esercente<>'' AND substr(data,1,4)=? GROUP BY esercente, valuta ORDER BY totale DESC""", (str(anno),)).fetchall()
