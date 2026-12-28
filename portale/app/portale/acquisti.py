"""I movimenti di carte e conti nelle spese, senza contare due volte quello che ha già un documento.

Di ogni movimento si dice che cos'è:
  acquisto   non ha un documento: conta da qui
  documento  la sua fattura, o più fatture pagate insieme, è in archivio: conta quella
  forse      somiglia a una spesa in archivio, ma non è sicuro: si chiede, e intanto non conta
  rimborso   soldi tornati da un acquisto: diminuiscono la spesa
  ipoteca    rata del mutuo di cui non si conoscono gli interessi; se si conoscono, contano solo quelli
  prestito   rata che restituisce un debito: contano solo gli interessi scritti nell'attestato della banca
  carta, giro, contanti, entrata   non sono spese
La risposta dell'utente sta in «scelta» («conta», «no» o il documento) e vince sempre.
"""
import json
import re
from collections import Counter, defaultdict
from datetime import date
from functools import lru_cache
from itertools import combinations

from . import carte, costi, db, fissi, impostazioni, persone
from .archivio import Rifiutato

STATI = {"acquisto": "Conta", "rimborso": "Toglie dalle spese", "documento": "Conta il documento", "forse": "Da abbinare", "carta": "Non conta: paga la carta", "giro": "Non conta: ricarica o trasferimento",
         "contanti": "Non conta: prelievo", "ipoteca": "Non conta: manca il preavviso con gli interessi", "prestito": "Non conta: restituisce un prestito", "entrata": "Non conta: entrata", "escluso": "Non conta: l'hai scelto tu"}
CONTANO, SENZA_DETTAGLIO = ("acquisto", "rimborso"), ("giro", "contanti")
COSTI_CARTA = re.compile(r"^(?:spese:|tax:|concessione limite|client fees|interess[ei] debitor[ei]|spese di elaborazione|tariffa di sollecito|tassa annua|commissione|correzione dell['’]importo arrotondato|transazione in chf \(estero\))", re.I)  # quello che la carta fa pagare per sé
SCONOSCIUTA = ("Carte e conti", "Senza documento")
VISIBILI = "stato IN ('archiviato','mancante')"
TIPI = ("Fattura", "Scontrino", "Ricevuta", "Richiamo", "Decisione")
CARTA_PAGATA = re.compile(r"\b(viseca|cembra(?! ?pay)|swisscard|mastercard|visa|cumulus|american express|paycard|topcard|carta di credito|kreditkarte|corn[eè]r ?card)\b", re.I)
NON_CARTA = re.compile(r"\b(leasing|prestito|carta di debito|debit card|(?:visa|mastercard) debit|debit mastercard)\b", re.I)
PAGAMENTO = re.compile(r"\b(pagament\w*|versament\w*|zahlung|einzahlung|payment|paiement|accredito lsv|addebito diretto)\b", re.I)
GRAZIE = re.compile(r"^(?:il )?(?:suo|vostro) (?:pagamento|versamento)\b.*\bgrazie\b|^ihre zahlung\b.*\bdanke\b|^votre paiement\b.*\bmerci\b|^your payment\b.*\bthank", re.I)  # così l'elenco di una carta chiama la sua fattura pagata
GIRO = re.compile(r"\b(revolut|moneysend|giroconto|trasferimento|conto proprio|kontoübertrag|virement interne|wise|n26|top.?up|ricarica (?:carta|conto|prepagata|twint)|(?:lsv|twi)\b.*\btwint)\b", re.I)
RICARICA = re.compile(r"\b(revolut|moneysend|wise|n26|top.?up|twint|ricarica)\b", re.I)
CONTANTI = re.compile(r"\b(prelievo|prelevamento|atm|bargeldbezug|cash (?:withdrawal|advance))\b", re.I)
NUMERO = re.compile(r"\bfattura\s*(?:n\.?|nr\.?)?\s*:?\s*(\d{2,})\b", re.I)
RATE = re.compile(r"\b(rat[ae]|acconto|acconti|a saldo|parziale)\b", re.I)
CAMBIO = {"EUR": (0.88, 1.14), "USD": (0.76, 1.04), "GBP": (1.02, 1.4), "PLN": (0.19, 0.28)}  # franchi per una unità, dal 2018
GENERICHE = set("""ufficio centro studio servizi servizio service cassa banca bank money card online shop store svizzera schweiz suisse switzerland swiss italia international società societa
assicurazione assicurazioni versicherung versicherungen farmacia ristorante garage comune città cantone ticino repubblica clinica ospedale dottor city info hotel park shop market parking centre center express point dal del con per san della delle dello degli dei dai dagli dalla alla alle allo agli nel nella sul sulla gmbh sagl group gruppo
lugano bellinzona locarno mendrisio chiasso nice paris milano roma como varese bergamo amsterdam berlin london consulenza immobiliare energia energy""".split())
TERMINALE = re.compile(r"^(?:pax|wal|lsp|nyx|sumup)\s*\*\s*|^scan2pay\s*:\s*", re.I)  # chi incassa per il negozio: non è il nome del negozio
ESTERO = re.compile(r"(?<![\d.,'])(\d[\d'.]*,\d\d|\d[\d']*\.\d\d) ([A-Z]{3})\b")
MUTUO = re.compile(r"\binteressi ?/ ?ammortamento\b", re.I)
INTERESSI = re.compile(r"\binteressi (?:di )?CHF (\d[\d'’]*\.\d\d)\b.*\bammortamento\b", re.I)
# Come la banca racconta un movimento, prima del nome: chi ha pagato con la carta o con TWINT, a chi va, da chi arriva.
CORNICE = re.compile(r"^(?:pagamento (?:a favore di|in entrata):\s*|(?:maestro|twint|(?:debit )?mastercard(?: debit)?|visa debit)\s+(?:\[carta \d+\]|[\dx*]{6,})\s*-\s*(?:acquisto pos|addebito carta|transazione atm/pos|acquisto[^-]*)\s*-\s*)", re.I)
ORDINE = re.compile(r"^pagamento a favore di\b", re.I)
PERMANENTE = re.compile(r"^ordine permanente\W*$", re.I)  # senza scrivere a chi va
IMPOSTE = re.compile(r"\b(?:ufficio esazione|ufficio (?:di |circondariale di )?tassazione|steueramt|steuerverwaltung|imposta (?:cantonale|comunale|federale))\b", re.I)
PRESTITO = re.compile(r"\binteressi addebitati nel (\d{4}) sono CHF (\d[\d'’]*\.\d\d)", re.I)
PRIVATO = re.compile(r"\b[^\W\d_]+, [^,>\d]+>\+\d{6,}")  # con TWINT una persona è «COGNOME, NOME>+telefono»
CODA = re.compile(r"\s+-\s+\d\d\.\d\d\.\d{4}(?: \d\d:\d\d)?$")
DOPO, PRIMA = 10, 120  # una fattura si paga fino a 120 giorni dopo la sua data; la data può anche essere di poco successiva


_ordinale = lru_cache(5000)(lambda g: date.fromisoformat(g).toordinal())
_chiave = lru_cache(5000)(lambda t: fissi.chiave(t))
_parole = lru_cache(20000)(lambda t: frozenset(re.findall(r"\w+", t)))


def _giorni(a, b):
    return _ordinale(a) - _ordinale(b)


@lru_cache(5000)
def _nome(mittente):
    """Le parole che distinguono un'azienda; quelle corte solo se vengono per prime."""
    parole = [p for p in re.findall(r"[^\W_]+", mittente.casefold()) if len(re.sub(r"\d", "", p)) > 2 and p not in GENERICHE]  # «Nome24» non è «Nome»
    return [p for p in parole if len(p) > 4 or p == parole[0]], parole[:1]


@lru_cache(20000)
def pulito(t):
    """Il nome del negozio o della persona, senza le parole della banca, la data e il numero di telefono."""
    return re.sub(r">\+?\d{6,}\s*", " ", CODA.sub("", CORNICE.sub("", t))) if CORNICE.search(t) else t


def _testo(m):
    return TERMINALE.sub("", pulito(m["descrizione"])).casefold()


def _di_casa(t, nomi):
    """Il testo comincia col nome di una persona di famiglia, in qualunque ordine: «Rossi, Anna» o «Anna Rossi Via …»."""
    prime = set(re.findall(r"[^\W\d_]+", t.casefold())[:4])
    return any({n[0], n[-1]} <= prime for n in nomi)


def _estero(m):
    """(centesimi, valuta) dell'acquisto prima del cambio, se la carta li scrive."""
    x = ESTERO.search(m["descrizione"])
    return (round(float(x[1].replace("'", "").replace(".", "").replace(",", ".") if "," in x[1] else x[1].replace("'", "")) * 100), x[2]) if x else None


def _stesso(d, testo, solo_prima=False):
    """L'azienda del documento è scritta nel movimento. Con «solo_prima» vale solo la prima parola del nome: le altre sono spesso un luogo."""
    return not _parole(testo).isdisjoint(_nome(d["mittente"] or "")[solo_prima])


def _spese(d):
    """Le spese del sollecito, quelle registrate o quelle scritte nel riassunto."""
    x = re.search(r"\bcompres[ei] CHF (\d+\.\d\d) di spese\b", d["riassunto"] or "")
    return d["spese_cent"] or (round(float(x[1]) * 100) if x else 0)


def _vicino(d, m):
    if d["pagato"] and abs(_giorni(m["data"], d["pagato"])) <= 7:
        return True
    passati = _giorni(m["data"], d["data"])
    return -DOPO <= passati <= (PRIMA if d["tipo"] not in ("Scontrino", "Ricevuta") else DOPO)


def _fuori(m, sulla_carta):
    """I movimenti che non sono spese, dal loro testo."""
    t = pulito(m["descrizione"])
    if m["importo_cent"] == 0:
        return "giro"
    if m["importo_cent"] < 0 and GRAZIE.search(t):  # anche se il conto ha il nome della banca e non quello della carta
        return "carta"
    if sulla_carta:
        return "carta" if m["importo_cent"] < 0 and PAGAMENTO.search(t) else "giro" if GIRO.search(t) else "contanti" if CONTANTI.search(t) else None
    return "carta" if CARTA_PAGATA.search(t) and not NON_CARTA.search(t) else "giro" if GIRO.search(t) else "contanti" if CONTANTI.search(t) else None


def _preavviso(c, m):
    """La lettera della banca con la stessa rata, che dice quanta parte sono interessi."""
    return next((d for d in c.execute(f"SELECT * FROM documento WHERE {VISIBILI} AND importo_cent=? AND abs(julianday(data)-julianday(?))<=45 ORDER BY abs(julianday(data)-julianday(?))", (m["importo_cent"], m["data"], m["data"]))
                 if INTERESSI.search(d["riassunto"] or "")), None)


def _fissa(c, m):
    """Il fornitore di un ordine permanente che non dice a chi va, se una sola spesa fissa ha quell'importo."""
    x = [] if m["esercente"] else c.execute("SELECT fornitore FROM fisso WHERE importo_cent=? AND valuta=? AND ogni=1 AND stato='attivo'", (m["importo_cent"], m["valuta"])).fetchall()
    return x[0][0] if len(x) == 1 else None


def esamina(c):
    """{movimento: (esito, [documenti])}, senza scrivere niente."""
    docs = [d for d in c.execute(f"SELECT * FROM documento WHERE {VISIBILI} AND importo_cent>0 AND data IS NOT NULL AND (tipo IN ({','.join('?' * len(TIPI))}) OR costo='si') ORDER BY data, id", TIPI)
            if d["acquisti_cent"] is None and not (d["tipo"] == "Richiamo" and d["fattura"])]  # un sollecito collegato è già la sua fattura
    di_carta = {d["id"]: d for d in c.execute("SELECT * FROM documento WHERE categoria=?", (carte.CONTI,)) if carte.di_carta(d)}
    ci_sono = {r[0] for r in c.execute(f"SELECT id FROM documento WHERE {VISIBILI}")}
    mov = c.execute("SELECT m.*, k.nome conto_nome FROM movimento m JOIN conto k ON k.id=m.conto ORDER BY m.data, m.id").fetchall()
    esito, liberi, usati = {}, [], set()
    miei = [f["nome"].casefold() for f in persone.famiglia(c) if " " in f["nome"]]
    di_casa = [n.split() for n in miei]
    # Da un'assicurazione arrivano rimborsi di prestazioni, che hanno il loro conteggio: non sono la restituzione di un premio.
    assicura = [r for r in c.execute("SELECT DISTINCT mittente FROM documento WHERE tipo IN ('Polizza','Conteggio prestazioni')")]
    prestiti = c.execute(f"SELECT * FROM documento WHERE {VISIBILI} AND area='Finanze' AND categoria='Prestiti' AND importo_cent>0 AND data IS NOT NULL").fetchall()
    # Un ordine permanente senza destinatario si ripete ogni mese: la risposta data una volta vale per gli altri uguali.
    detto = {(m["importo_cent"], m["valuta"]): m["scelta"] for m in mov if m["scelta"] in ("conta", "no") and PERMANENTE.search(m["descrizione"])}

    def rata(m):
        """Restituisce un prestito: ha l'importo della sua polizza e va alla banca, a sé stessi o a nessuno scritto."""
        t = _testo(m)
        return m["importo_cent"] > 0 and any(d["importo_cent"] == m["importo_cent"] and (d["valuta"] or "CHF") == m["valuta"] and abs(_giorni(m["data"], d["data"])) <= 400
                                             and (PERMANENTE.search(t) or _di_casa(t, di_casa) or _stesso(d, t)) for d in prestiti)
    regolari = Counter((m["conto"], m["esercente"]) for m in mov if m["importo_cent"] < 0)
    cognomi = {n[-1] for n in di_casa}
    uscite = defaultdict(list)
    for m in mov:
        if m["importo_cent"] > 0 and m["esercente"]:
            uscite[m["esercente"].split()[0]].append(m)
    for m in mov:
        sulla_carta = m["documento"] in di_carta or bool(carte.CARTA.search(m["conto_nome"]))
        if m["scelta"] == "conta":
            esito[m["id"]] = ("rimborso" if m["importo_cent"] < 0 else "acquisto", [])
        elif m["scelta"] == "no":
            esito[m["id"]] = ("escluso", [])
        elif m["scelta"] in ci_sono:
            esito[m["id"]] = ("documento", [m["scelta"]])
            usati.add(m["scelta"])
        elif m["documento"] in di_carta and di_carta[m["documento"]]["costo"] == "si":  # l'utente conta la fattura intera
            esito[m["id"]] = ("documento", [m["documento"]])
        elif not sulla_carta and rata(m):
            esito[m["id"]] = ("prestito", [])
        elif che := _fuori(m, sulla_carta):
            esito[m["id"]] = (che, [])
        elif sulla_carta and any(n in m["descrizione"].casefold() for n in miei):  # dalla carta a sé stessi, o il contrario
            esito[m["id"]] = ("giro", [])
        elif not sulla_carta and CORNICE.search(m["descrizione"]) and _di_casa(_testo(m), di_casa):
            esito[m["id"]] = ("giro", [])
        elif m["importo_cent"] > 0 and MUTUO.search(m["descrizione"]):
            esito[m["id"]] = ("acquisto", [p["id"]]) if (p := _preavviso(c, m)) else ("ipoteca", [])
        elif m["importo_cent"] < 0:
            # Sul conto entrano anche stipendi e rimborsi della cassa malati: è un rimborso solo se da lì si era comprato almeno per quella cifra, e va chiesto.
            # Chi versa di continuo è un datore di lavoro, e pochi franchi non valgono una domanda.
            comprato = m["esercente"] and regolari[m["conto"], m["esercente"]] < 6 and m["importo_cent"] <= -2000 and "deposito contanti" not in m["descrizione"].casefold() and any(
                0 <= _giorni(m["data"], x["data"]) <= 90 and x["importo_cent"] >= -m["importo_cent"] and (x["esercente"] == m["esercente"] or m["esercente"].split()[0] not in cognomi) for x in uscite[m["esercente"].split()[0]]) and not any(_stesso(a, _testo(m), solo_prima=True) for a in assicura)
            esito[m["id"]] = ("rimborso" if sulla_carta else "forse" if comprato else "entrata", [])
        else:
            liberi.append((m, _testo(m)))

    def prendi(passo):
        nonlocal liberi
        resto, restano = [], defaultdict(list)
        for d in docs:
            if d["id"] not in usati:
                restano[d["valuta"] or "CHF"].append(d)
        for m, t in liberi:
            if trovati := passo(m, t, restano[m["valuta"]]):
                che, quali = trovati
                usati.update(d["id"] for d in quali)
                esito[m["id"]] = (che, [d["id"] for d in quali])
                for v, dd in restano.items():
                    restano[v] = [d for d in dd if d["id"] not in usati]
            else:
                resto.append((m, t))
        liberi = resto

    piu_vicino = lambda m, x: min(x, key=lambda d: (abs(_giorni(m["data"], d["pagato"] or d["data"])), d["id"]), default=None)

    def uguale(m, t, x):
        # PayPal attacca al nome altre lettere: con lo stesso importo basta che cominci uguale.
        comincia = lambda d: any(len(p) > 6 and re.search(rf"\b{re.escape(p)}", t) for p in re.findall(r"[^\W\d_]+", (d["mittente"] or "").casefold())[:1] if p not in GENERICHE)
        d = piu_vicino(m, [d for d in x if d["importo_cent"] == m["importo_cent"] and (_stesso(d, t) or comincia(d)) and _vicino(d, m)])
        return d and ("documento", [d])

    def in_anticipo(m, t, x):
        """Pagata col portale dell'azienda qualche giorno prima della data della fattura."""
        d = piu_vicino(m, [d for d in x if d["importo_cent"] == m["importo_cent"] and _stesso(d, t) and -15 <= _giorni(m["data"], d["data"]) < 0])
        return d and ("documento", [d])

    vicini = lambda d, m, n: min(abs(_giorni(m["data"], g)) for g in (d["data"], d["pagato"]) if g) <= n

    def estero(m, t, x):
        """Pagata in franchi, ma la carta scrive l'importo di prima del cambio: è quello della fattura."""
        if e := _estero(m):
            d = piu_vicino(m, [d for d in docs if d["id"] not in usati and (d["importo_cent"], d["valuta"] or "CHF") == e and _vicino(d, m) and (_stesso(d, t) or e[0] % 500 and vicini(d, m, 3))])
            return d and ("documento", [d])

    def insieme(m, t, x):
        suoi = [d for d in x if d["importo_cent"] < m["importo_cent"] and _stesso(d, t) and _vicino(d, m)][-12:]
        for n in (2, 3, 4):
            if g := next((g for g in combinations(suoi, n) if sum(d["importo_cent"] for d in g) == m["importo_cent"]), None):
                return "documento", list(g)

    def senza_nome(m, t, x):
        """Stesso importo, ma l'azienda è scritta in un altro modo."""
        def va(d):
            if d["importo_cent"] != m["importo_cent"]:
                return False
            if d["pagato"] and abs(_giorni(m["data"], d["pagato"])) <= 3 or abs(_giorni(m["data"], d["data"])) <= 3:
                return True
            return m["importo_cent"] % 500 != 0 and d["tipo"] in ("Fattura", "Richiamo", "Decisione") and 0 <= _giorni(m["data"], d["data"]) <= 60
        return piu_vicino(m, [d for d in x if va(d)])

    def intermediario(m, t, x):
        """La banca scrive chi incassa per il negozio. Se due pagamenti diversi, di importo non tondo, trovano ognuno una fattura dello stesso negozio, il dubbio è risolto."""
        d = senza_nome(m, t, x)
        n = NUMERO.search(m["descrizione"])
        if d and n and re.search(rf"\b{n[1]}\b", f"{d['titolo']} {d['riassunto']}"):
            return "documento", [d]
        # Dal conto, un importo alto e non tondo, o pagato il giorno scritto sulla fattura, è lei se nessun'altra fattura ha lo stesso importo.
        if d and not carte.CARTA.search(m["conto_nome"]) and sum(y["importo_cent"] == m["importo_cent"] for y in docs) == 1 and (
                m["importo_cent"] >= 10000 and m["importo_cent"] % 500 and _giorni(m["data"], d["data"]) >= 0 or d["pagato"] and abs(_giorni(m["data"], d["pagato"])) <= 1):
            return "documento", [d]
        if not d or not m["esercente"]:
            return None
        if noti.get(m["esercente"]) == _chiave(d["mittente"]):
            return "documento", [d]
        # Un importo tondo vale solo insieme a uno non tondo, e se tutti e due i pagamenti sono dei giorni della loro fattura.
        altri = [y for z, _ in liberi if z["id"] != m["id"] and z["esercente"] == m["esercente"] and (z["importo_cent"] % 500 or m["importo_cent"] % 500) and z["importo_cent"] != m["importo_cent"]
                 and (y := senza_nome(z, "", [q for q in docs if (q["valuta"] or "CHF") == z["valuta"]])) and y["id"] != d["id"] and _chiave(y["mittente"]) == _chiave(d["mittente"])
                 and (z["importo_cent"] % 500 and m["importo_cent"] % 500 or vicini(d, m, 3) and vicini(y, z, 3))]
        if altri:
            noti[m["esercente"]] = _chiave(d["mittente"])
            return "documento", [d]

    noti = {}
    suo = lambda d, m, t, **k: _stesso(d, t, **k) or bool(m["esercente"]) and noti.get(m["esercente"]) == _chiave(d["mittente"])

    def in_piu_volte():
        """Una fattura pagata con più passaggi della carta negli stessi giorni: insieme fanno il suo importo."""
        nonlocal liberi
        per_giorno = defaultdict(list)
        for m, t in liberi:
            per_giorno[_ordinale(m["data"])].append((m, t))
        for d in docs:
            if d["id"] in usati:
                continue
            giorni = sorted({_ordinale(g) + k for g in (d["data"], d["pagato"]) if g for k in range(-7, 8)})
            intorno = [(m, t) for g in giorni for m, t in per_giorno.get(g, ()) if m["id"] not in esito]
            v, g = d["valuta"] or "CHF", None
            giusti = {d["importo_cent"], d["importo_cent"] - (_spese(d) if d["tipo"] == "Richiamo" else 0)}  # un sollecito si paga anche senza le sue spese
            quanto = {m["id"]: m["importo_cent"] if m["valuta"] == v else e[0] for m, t in intorno if (m["valuta"] == v or (e := _estero(m)) and e[1] == v) and suo(d, m, t)}
            for n in (2, 3, 4):
                if g := g or next((g for g in combinations(list(quanto)[-12:], n) if sum(quanto[i] for i in g) in giusti), None):
                    break
            if g:
                usati.add(d["id"])
                esito.update({i: ("documento", [d["id"]]) for i in g})
                liberi = [(m, t) for m, t in liberi if m["id"] not in g]

    def a_rate():
        """Una fattura di più mesi pagata ogni mese: due o più parti uguali che insieme fanno al massimo il suo importo."""
        nonlocal liberi
        per_nome = defaultdict(list)
        for m, t in liberi:
            for p in _parole(t):
                per_nome[p].append(m)
        for d in docs:
            if d["id"] in usati or d["tipo"] != "Fattura":
                continue
            suoi = [m for p in _nome(d["mittente"] or "")[1] for m in per_nome.get(p, ()) if m["id"] not in esito]
            for n in range(2, 13) if len(suoi) > 1 else ():
                parti = [m for m in suoi if m["valuta"] == (d["valuta"] or "CHF") and abs(m["importo_cent"] * n - d["importo_cent"]) <= n and -DOPO <= _giorni(m["data"], d["data"]) <= 31 * n + 60][:n]
                if len(parti) > 1 and (len(parti) == n or n <= 4):
                    usati.add(d["id"])
                    esito.update({m["id"]: ("documento", [d["id"]]) for m in parti})
                    presi = {m["id"] for m in parti}
                    liberi = [(m, t) for m, t in liberi if m["id"] not in presi]
                    break

    def dubbio(m, t, x):
        d = senza_nome(m, t, x)
        if not d and not carte.CARTA.search(m["conto_nome"]) and ORDINE.search(m["descrizione"]):
            # Lo stesso importo alla stessa azienda, ma molto dopo; o una sua fattura recente ancora senza pagamento, di un importo simile.
            sue = [y for y in x if _stesso(y, t, solo_prima=True)]
            d = piu_vicino(m, [y for y in sue if y["importo_cent"] == m["importo_cent"] and 0 <= _giorni(m["data"], y["data"]) <= 270]) or piu_vicino(
                m, [y for y in sue if y["tipo"] == "Fattura" and 0 <= _giorni(m["data"], y["data"]) <= 60 and y["importo_cent"] // 4 <= m["importo_cent"] <= y["importo_cent"] * 3 // 2])
            return d and ("forse", [d])
        # Un importo piccolo si ripete per caso: lontano dalla data non vale una domanda.
        return d and (m["importo_cent"] >= 5000 or abs(_giorni(m["data"], d["pagato"] or d["data"])) <= 3) and ("forse", [d])

    for passo in (uguale, in_anticipo, estero, insieme, intermediario):
        prendi(passo)
    in_piu_volte()
    a_rate()
    saldati = set(usati)  # hanno già il loro pagamento intero: un altro importo è di un'altra fattura
    prendi(dubbio)
    con_nome, con_chiave = defaultdict(list), defaultdict(list)
    for d in docs:
        con_chiave[_chiave(d["mittente"])].append(d)
        for p in _nome(d["mittente"] or "")[1]:
            con_nome[p].append(d)
    for m, t in liberi:
        candidati = [d for p in _parole(t) for d in con_nome.get(p, ())] + (con_chiave.get(noti[m["esercente"]], []) if m["esercente"] and m["esercente"] in noti else [])
        def parte(d):
            if d["id"] in saldati or not suo(d, m, t, solo_prima=True):  # l'importo è diverso: il nome deve essere proprio il suo
                return False
            if (d["valuta"] or "CHF") != m["valuta"]:  # pagata in franchi, fattura in un'altra valuta
                lo, hi = CAMBIO.get(d["valuta"], (0, 0)) if m["valuta"] == "CHF" else (0, 0)
                return d["id"] not in usati and _vicino(d, m) and lo * d["importo_cent"] <= m["importo_cent"] <= hi * d["importo_cent"]
            if d["tipo"] in ("Scontrino", "Ricevuta") and abs(_giorni(m["data"], d["data"])) <= 1 and d["importo_cent"] // 2 <= m["importo_cent"] < d["importo_cent"]:
                return d["id"] not in usati  # lo stesso giorno nello stesso negozio: il resto può essere un buono
            if d["tipo"] == "Fattura" and d["id"] not in usati and vicini(d, m, 3) and d["importo_cent"] // 4 <= m["importo_cent"] < d["importo_cent"]:
                return True  # una parte della fattura: il resto può essere pagato in un altro modo
            return d["importo_cent"] > m["importo_cent"] and 0 <= _giorni(m["data"], d["data"]) <= 400 and bool(RATE.search(f"{d['titolo']} {d['riassunto']} {m['descrizione']}"))
        d = piu_vicino(m, [d for d in candidati if parte(d)])
        scritto = d and re.search(rf"(?<![\d'.]){re.escape(f"{m['importo_cent'] / 100:.2f}")}(?!\d)", re.sub(r"(?<=\d)['’](?=\d{3})", "", d["riassunto"] or ""))
        # Un ordine alla banca che riporta solo il nome di casa non dice a chi sono andati i soldi.
        muto = not d and not carte.CARTA.search(m["conto_nome"]) and not CORNICE.search(m["descrizione"]) and _di_casa(t, di_casa)
        if not d and not carte.CARTA.search(m["conto_nome"]) and PERMANENTE.search(m["descrizione"]) and not _fissa(c, m):
            esito[m["id"]] = ({"conta": "acquisto", "no": "escluso"}.get(detto.get((m["importo_cent"], m["valuta"])), "forse"), [])
            continue
        esito[m["id"]] = ("documento" if scritto else "forse", [d["id"]]) if d else ("forse" if muto else "acquisto", [])  # «saldo di CHF 1'234.50 con la carta»: è lui
    return esito


def _chi(c):
    """Funzione che dà (mittente, area, categoria) a un movimento, come nei documenti della stessa azienda."""
    conti = dict(c.execute("SELECT id, nome FROM conto").fetchall())
    noti, nostro = defaultdict(list), persone.nostro(c)  # la cartella di chi è fuori dalla famiglia non va data a un movimento
    for d in c.execute(f"SELECT * FROM documento WHERE {VISIBILI} AND importo_cent IS NOT NULL AND mittente<>'' AND area<>'' ORDER BY data DESC, id"):
        if nostro(d) and not carte.di_carta(d) and costi.conta(d) == "si":
            noti[d["mittente"]].append(d)

    def chi(m):
        t = _testo(m)
        if COSTI_CARTA.search(t):
            return conti[m["conto"]], SCONOSCIUTA[0], "Interessi e commissioni"
        if fissa := _fissa(c, m):
            t = fissa.casefold()
        if IMPOSTE.search(t):  # può essere un'imposta o una multa: senza il documento non si sa
            return "Ufficio esazione" if "esazione" in t else (m["esercente"] or t[:40]).title(), "Imposte", "Imposte da verificare"
        persona = PRIVATO.search(m["descrizione"])  # un nome o un cognome in comune non basta: ne servono due
        suoi = next((dd for dd in noti.values() if _stesso(dd[0], t, solo_prima=True) and (not persona or len(_parole(t) & _parole(dd[0]["mittente"].casefold())) > 1)), None)
        if t.startswith("comune di ") and suoi and any(d["area"] == "Imposte" for d in suoi):  # al Comune si pagano anche le imposte
            return suoi[0]["mittente"], "Imposte", "Imposte da verificare"
        if not suoi:
            return (m["esercente"] or pulito(m["descrizione"])[:40]).title(), *SCONOSCIUTA
        return suoi[0]["mittente"], *Counter((d["area"], d["categoria"] or "") for d in suoi).most_common(1)[0][0]
    return chi


def collega(c):
    """Ricalcola che cos'è ogni movimento. Una risposta dell'utente resta, finché il documento scelto è in archivio."""
    with db.insieme(c):  # come nei solleciti: niente cambia a metà del conto
        _collega(c)


def _collega(c):
    carte.collega(c, impostazioni.acceso(c, "movimenti_spese"))
    if not c.execute("SELECT 1 FROM movimento LIMIT 1").fetchone():
        return
    chi, esiti = _chi(c), esamina(c)
    for m in c.execute("SELECT * FROM movimento").fetchall():
        che, quali = esiti[m["id"]]
        rata = _preavviso(c, m) if che == "acquisto" and MUTUO.search(m["descrizione"]) else None
        interessi = rata and int(re.sub(r"\D", "", INTERESSI.search(rata["riassunto"])[1]))
        nuovo = (che, json.dumps(quali), *((rata["mittente"], rata["area"], rata["categoria"] or "") if rata else chi(m) if che in CONTANO else ("", "", "")), interessi)
        if nuovo != tuple(m[k] for k in ("esito", "documenti", "mittente", "area", "categoria", "conta_cent")):
            c.execute("UPDATE movimento SET esito=?, documenti=?, mittente=?, area=?, categoria=?, conta_cent=? WHERE id=?", (*nuovo, m["id"]))
    saldati = {d["id"] for d, mm in _pagate(c)} if attivi(c) else set()
    for d in c.execute("SELECT id, saldato FROM documento").fetchall():
        if bool(d["saldato"]) != (d["id"] in saldati):
            c.execute("UPDATE documento SET saldato=? WHERE id=?", (int(d["id"] in saldati), d["id"]))


def righe(c, visibile=lambda d: True, dove="1=1", val=()):
    """I movimenti con la stessa forma di un documento, così conti e filtri valgono per tutti e due."""
    vuoto = dict.fromkeys(r["name"] for r in c.execute("PRAGMA table_info(documento)"))
    di_chi = {r["id"]: r["persone"] for r in c.execute("SELECT id, persone FROM documento WHERE id IN (SELECT documento FROM movimento)")}
    esito = []
    for m in c.execute(f"SELECT m.*, k.nome conto_nome, k.persona FROM movimento m JOIN conto k ON k.id=m.conto WHERE {dove} ORDER BY m.data DESC, m.id DESC", val):
        nomi = di_chi.get(m["documento"]) or "[]"
        d = vuoto | {"id": f"movimento:{m['id']}", "tipo": "Movimento", "stato": "archiviato", "titolo": pulito(m["descrizione"]), "mittente": m["mittente"] or pulito(m["descrizione"])[:40], "area": m["area"], "categoria": m["categoria"],
                     "data": m["data"], "importo_cent": m["importo_cent"] if m["conta_cent"] is None else m["conta_cent"], "rata_cent": m["importo_cent"] if m["conta_cent"] is not None else None, "valuta": m["valuta"], "costo": "si" if m["esito"] in CONTANO else "no", "persone": nomi if nomi != "[]" else json.dumps([m["persona"]] if m["persona"] else []),
                     "animali": "[]", "persone_mano": 0, "paga_altro": 0, "divisa": 0, "pagato_si": 0, "spese_cent": 0, "da_verificare": 0, "aggiunto": "", "riassunto": "",
                     "movimento": m["id"], "esito": m["esito"], "conto_nome": m["conto_nome"], "documenti": json.loads(m["documenti"]), "scelta": m["scelta"], "origine": m["documento"]}
        if visibile(d):
            esito.append(d)
    return esito


def attivi(c):
    return impostazioni.acceso(c, "movimenti_spese")


def spese(c, visibile=lambda d: True):
    """I documenti e, con loro, i rimborsi e i movimenti che contano perché un documento non c'è."""
    from . import rimborsi  # qui dentro: usa questo modulo
    docs = costi.righe(c, visibile)
    altre = rimborsi.righe(c, visibile) + interessi_prestiti(c, visibile) + (righe(c, visibile, f"m.esito IN {CONTANO}") if attivi(c) else [])
    return sorted(docs + altre, key=lambda d: d["data"] or "") if altre else docs


def interessi_prestiti(c, visibile=lambda d: True):
    """Di un prestito costano gli interessi, quando la banca scrive quanti sono: uno per anno, con la forma di una spesa."""
    esito = {}
    for d in c.execute(f"SELECT * FROM documento WHERE {VISIBILI} AND area='Finanze' AND categoria='Prestiti' ORDER BY data, id"):
        if visibile(d) and costi.conta(d) != "si" and d["costo"] != "no":
            for anno, n in PRESTITO.findall(d["riassunto"] or ""):
                esito[d["mittente"], anno] = dict(d) | {"id": f"interessi:{d['id']}:{anno}", "tipo": "Interessi", "titolo": f"Interessi del prestito, {anno}", "data": f"{anno}-12-31", "anno_riferimento": int(anno), "importo_cent": int(re.sub(r"\D", "", n)),
                                                        "costo": "si", "quota_cent": None, "pagato_cent": None, "acquisti_cent": None, "fattura": None, "paga_altro": 0, "divisa": 0, "spese_cent": 0, "pagato_si": 0, "conteggio": d["id"], "da_verificare": 0}
    return list(esito.values())


def dubbi(c, visibile=None):
    return righe(c, visibile or persone.nostro(c), "m.esito='forse'") if attivi(c) else []


def gruppi(c):
    """I dubbi raccolti per la domanda che fanno: [{chiave, titolo, testo, scelte: [(valore, etichetta)], righe, serie}]. Una risposta può valere per tutto il gruppo."""
    x, preso = dubbi(c), lambda i: c.execute("SELECT * FROM documento WHERE id=?", (i,)).fetchone()
    suo = {m["movimento"]: preso(m["documenti"][0]) for m in x if m["documenti"]}
    quanti, per = Counter(d["mittente"] for d in suo.values()), defaultdict(list)
    for m in x:
        d = suo.get(m["movimento"])
        k = ("entrate" if m["importo_cent"] < 0 else "ordini" if not d and PERMANENTE.search(m["titolo"]) else "nomi" if not d
             else "assicurazioni" if d["area"] in ("Assicurazioni", "Previdenza") else f"azienda:{d['mittente']}" if quanti[d["mittente"]] >= 5 else "altri")
        per[k].append(m)
    conta, no, suoi = ("conta", "Conta tutti"), ("no", "Non contarne nessuno"), ("documento", "Sono quelli dei documenti")
    testi = {"assicurazioni": ("Assicurazioni", "L'importo è quello di un documento di mesi prima, o quasi uguale. Se sono altri premi, contano.", [suoi, ("conta", "Sono altre spese, conta tutti")]),
             "altri": ("Altri pagamenti con un documento simile", "Qui ogni caso è diverso: rispondi uno per uno, oppure metti la spunta su più voci e rispondi una volta sola.", []),
             "ordini": ("Ordini permanenti senza destinatario", "La banca non scrive a chi vanno. La risposta vale anche per i prossimi con lo stesso importo.", []),
             "nomi": ("Ordini con scritto solo un nome di famiglia", "Non si vede a chi sono andati i soldi.", [conta, no]),
             "entrate": ("Entrate che forse sono rimborsi", "Un rimborso diminuisce le spese, un'altra entrata non cambia niente.", [("no", "Nessuna è un rimborso")])}
    esito = []
    for k in sorted(per, key=lambda k: (not k.startswith("azienda:"), list(testi).index(k) if k in testi else 0, k)):
        titolo, testo, scelte = testi.get(k) or (k.split(":", 1)[1], "Gli importi sono diversi da quelli delle fatture. Possono essere rate di un acquisto, oppure pagamenti di fatture che contano già.", [("conta", "Sono altre spese, conta tutti"), ("no", "Sono già nelle fatture, non contarli")])
        serie = defaultdict(list)
        for m in per[k] if k == "ordini" else []:
            serie[m["importo_cent"], m["valuta"]].append(m)
        esito.append({"chiave": k, "titolo": titolo, "testo": testo, "scelte": scelte if len(per[k]) > 1 else [], "righe": per[k], "somma": sum(abs(m["importo_cent"]) for m in per[k] if m["valuta"] == "CHF"),
                      "serie": [{"chiave": f"ordini:{n}:{v}", "importo": n, "valuta": v, "volte": len(mm), "dal": mm[-1]["data"], "al": mm[0]["data"]} for (n, v), mm in serie.items()]})
    return esito


def scegli_gruppo(c, chiave, scelta):
    """Una risposta per tutti i movimenti del gruppo, o di una serie di ordini permanenti uguali. Restituisce quanti sono."""
    gg = gruppi(c)
    g = next((g for g in gg if g["chiave"] == chiave), None)
    if g:
        scelte, mm = [k for k, _ in g["scelte"]], g["righe"]
    else:
        scelte, mm = ["conta", "no"], [m for g in gg if g["chiave"] == "ordini" for m in g["righe"] if chiave == f"ordini:{m['importo_cent']}:{m['valuta']}"]
    if not mm or scelta not in scelte:
        raise Rifiutato("A questa domanda hai già risposto: ricarica la pagina")
    c.executemany("UPDATE movimento SET scelta=? WHERE id=?", [(m["documenti"][0] if scelta == "documento" else scelta, m["movimento"]) for m in mm])
    collega(c)
    return len(mm)


def di(c, documento):
    """I movimenti che pagano questo documento."""
    return c.execute("SELECT m.*, k.nome conto_nome FROM movimento m JOIN conto k ON k.id=m.conto, json_each(m.documenti) x WHERE m.esito='documento' AND x.value=? ORDER BY m.data", (documento,)).fetchall()


def nascosto(m):
    """Soldi usciti senza dire che cosa hanno comprato: un prelievo o una ricarica. Un giroconto tra i propri conti o in famiglia non è una spesa nascosta."""
    return m["importo_cent"] > 0 and (m["esito"] == "contanti" or m["esito"] == "giro" and bool(RICARICA.search(m["titolo"] if "titolo" in m.keys() else m["descrizione"])))


def senza_dettaglio(mov):
    """{valuta: uscite in ricariche e prelievi}: di quei soldi non si vede che cosa hanno comprato."""
    somme = defaultdict(int)
    for m in mov:
        if nascosto(m):
            somme[m["valuta"]] += m["importo_cent"]
    return dict(somme)


def _emittente(t):
    """Chi manda il conto della carta: la stessa carta ha nomi diversi in banca e nel suo elenco."""
    x = {p.casefold() for p in CARTA_PAGATA.findall(t)}
    return "Cembra" if x & {"cembra", "cumulus"} else "Viseca" if x & {"viseca", "visa"} else min(x).capitalize() if x else None


def _ricevuto(m):
    """La fattura pagata, vista dall'elenco della carta: non dice niente sugli acquisti."""
    return m["esito"] == "carta" and m["importo_cent"] < 0


def senza_elenco(mov):
    """[(carta, valuta, pagato, manca)]: quanto è stato pagato dal conto a ogni carta e quanto di quello non si ritrova nei suoi acquisti."""
    pagato, noto = defaultdict(int), defaultdict(int)
    pagamenti, di_chi = [m for m in mov if m["esito"] == "carta" and m["importo_cent"] > 0], defaultdict(Counter)
    for m in mov:  # una carta con il nome della sola banca: chi la emette lo dice il pagamento uscito dal conto
        if _ricevuto(m) and not carte.CARTA.search(m["conto_nome"]):
            di_chi[m["conto_nome"]].update({_emittente(p["titolo"]) for p in pagamenti if (p["importo_cent"], p["valuta"]) == (-m["importo_cent"], m["valuta"]) and abs(_giorni(p["data"], m["data"])) <= 7} - {None})
    for m in mov:
        if carte.CARTA.search(m["conto_nome"]) or di_chi.get(m["conto_nome"]):
            if m["esito"] != "carta":
                noto[_emittente(m["conto_nome"]) or di_chi[m["conto_nome"]].most_common(1)[0][0], m["valuta"]] += m["importo_cent"]
        elif m["esito"] == "carta":
            pagato[_emittente(m["titolo"]), m["valuta"]] += m["importo_cent"]
    return sorted(((k, v, n, n - max(0, noto[k, v])) for (k, v), n in pagato.items() if k and n - max(0, noto[k, v]) >= 5000), key=lambda x: -x[3])


def _pagate(c):
    """[(documento, movimenti)]: fatture e solleciti che i movimenti saldano per intero."""
    pagano = defaultdict(list)
    for m in c.execute("SELECT * FROM movimento WHERE esito='documento' ORDER BY data, id"):
        for i in json.loads(m["documenti"]):
            pagano[i].append(m)
    return [(d, mm) for d in c.execute(f"SELECT * FROM documento WHERE {VISIBILI} AND tipo IN ('Fattura','Richiamo') AND importo_cent>0 ORDER BY data DESC, id").fetchall()
            if (mm := pagano.get(d["id"])) and ((d["valuta"] or "CHF") != mm[0]["valuta"] or sum(m["importo_cent"] for m in mm) >= d["importo_cent"])]


def da_segnare(c):
    """[(documento, giorno, movimento)]: fatture che i movimenti saldano per intero, ma senza quella data del pagamento. Cambia solo se l'utente lo conferma."""
    return [(d, mm[-1]["data"], mm[-1]["id"]) for d, mm in _pagate(c)
            if not (d["paga_altro"] or d["pagato_mano"] and not d["pagato_si"] or d["pagato_cent"] is not None) and (not d["pagato"] or abs(_giorni(d["pagato"], mm[-1]["data"])) > 7)]


def segna_pagate(c, scelte):
    n = 0
    for d, giorno, _ in da_segnare(c):
        if d["id"] in scelte:
            c.execute("UPDATE documento SET pagato=?, pagato_si=1, pagato_mano=1 WHERE id=?", (giorno, d["id"]))
            n += 1
    return n


def periodi(mov):
    """[(conto, dal, al)]: i giorni per cui ci sono i movimenti. Più di un mese senza niente è un periodo che manca."""
    esito, mov = [], [m for m in mov if not _ricevuto(m)]
    for conto in sorted({m["conto_nome"] for m in mov}):
        for g in sorted({m["data"] for m in mov if m["conto_nome"] == conto}):
            if esito and esito[-1][0] == conto and _giorni(g, esito[-1][2]) <= 31:
                esito[-1] = (conto, esito[-1][1], g)
            else:
                esito.append((conto, g, g))
    return esito


def mesi(mov, anno):
    """I mesi di quell'anno in cui ci sono movimenti, da 1 a 12."""
    return {int(m["data"][5:7]) for m in mov if m["data"][:4] == str(anno) and not _ricevuto(m)}


def scegli(c, n, scelta):
    """Risposta dell'utente: «conta», «no», il documento a cui il movimento appartiene (anche uno che il portale non propone), oppure vuoto per tornare alla regola."""
    m = c.execute("SELECT * FROM movimento WHERE id=?", (n,)).fetchone()
    if not m:
        raise Rifiutato("Questo movimento non c'è più")
    if scelta not in ("conta", "no", "") and not c.execute(f"SELECT 1 FROM documento WHERE {VISIBILI} AND id=?", (scelta,)).fetchone():
        raise Rifiutato("Scelta non valida")
    c.execute("UPDATE movimento SET scelta=? WHERE id=?", (scelta or None, n))
    collega(c)
