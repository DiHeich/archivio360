"""Stato dei documenti. La cartella sul PC comanda su file, area e categoria; Paperless sui dati descrittivi."""
import hashlib
import json
import logging
import threading
import uuid
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from . import db
from .paperless import ATTESA, CESTINO, VERIFICARE, ErrorePaperless

log = logging.getLogger("portale")
# Il portale è un solo processo: chi scrive in Paperless e chi rilegge le modifiche non si incrociano mai.
BLOCCO = threading.RLock()

AREE = {
    "Persona e famiglia": ["Documenti d'identità", "Stato civile", "Famiglia"],
    "Casa": ["Proprietà e PPP", "Ipoteca", "Energia e acqua", "Lavori e manutenzione", "Tasse e contributi", "Affitto"],
    "Finanze": ["Conti e carte", "Investimenti", "Prestiti", "Fatture varie"],
    "Imposte": ["Dichiarazioni", "Tassazioni e conguagli", "Certificati fiscali"],
    "Assicurazioni": ["Cassa malati", "Casa e responsabilità civile", "Veicoli", "Vita e infortuni", "Altre"],
    "Previdenza": ["AVS AI", "Cassa pensione", "Terzo pilastro"],
    "Salute": ["Referti e visite", "Esami di laboratorio", "Radiologia", "Ricette e terapie", "Vaccinazioni", "Fatture mediche"],
    "Lavoro e formazione": ["Contratti", "Salari", "Certificati di lavoro", "Diplomi e corsi"],
    "Veicoli e mobilità": ["Veicoli", "Patente", "Trasporti pubblici"],
    "Acquisti e garanzie": ["Scontrini e garanzie", "Manuali", "Telefonia e abbonamenti"],
    "Legale e autorità": ["Contratti e atti", "Corrispondenza autorità", "Procedimenti e multe"],
    "Corrispondenza e ricordi": ["Lettere", "Ricordi", "Altro"],
    "Animali": ["Veterinario", "Cibo e accessori", "Documenti e assicurazioni"],
    "Altre persone": [],
}
BASE = {a: list(cc) for a, cc in AREE.items()}
DESCRITTIVI = ("titolo", "data", "mittente", "tipo", "importo_cent", "valuta", "scadenza", "anno_riferimento", "iban", "riferimento",
               "riassunto", "parole")
AMMESSI = {"application/pdf": (b"%PDF-",), "image/jpeg": (b"\xff\xd8\xff",), "image/png": (b"\x89PNG\r\n\x1a\n",), "image/tiff": (b"II*\0", b"MM\0*")}


NON_LETTO = "Documento da leggere"  # titolo che il programma di archiviazione dà a ciò che il modello non ha saputo leggere


class Rifiutato(ValueError):
    """Richiesta non valida, con un messaggio da mostrare."""


def usa_cartelle(c):
    """Aggiorna AREE sul posto: aree e categorie possono nascere mentre il portale è acceso."""
    nuove = json.loads(db.leggi_impostazione(c, "cartelle", "null")) or BASE
    if nuove != AREE or list(nuove) != list(AREE):
        AREE.clear()
        AREE.update({a: list(cc) for a, cc in nuove.items()})


def ricevi_cartelle(c, dati):
    """L'elenco che il programma di archiviazione tiene in _metadati/cartelle.json. L'area Salute resta sempre: protegge i dati medici."""
    try:
        aree = {str(a["nome"])[:80]: [str(k["nome"])[:80] for k in a["categorie"]] for a in dati["aree"][:99]}
    except (KeyError, TypeError, AttributeError):
        raise Rifiutato("L'elenco delle cartelle non è valido") from None
    if "Salute" not in aree or any(not n.strip() or set("|/\\") & set(n) for a, cc in aree.items() for n in (a, *cc)):
        raise Rifiutato("L'elenco delle cartelle non è valido")
    db.scrivi_impostazione(c, "cartelle", json.dumps(aree, ensure_ascii=False))
    usa_cartelle(c)


def medico(d) -> bool:
    return d["area"] == "Salute" or bool(d["sensibile"]) or d["tipo"] == "Conteggio prestazioni"


def anni_fiscali(d) -> list[int]:
    """Gli anni per cui il documento serve. Quasi sempre uno; un contratto o una stima possono servire in più dichiarazioni."""
    return sorted({d["anno_fiscale"], *json.loads(d["altri_anni_fiscali"])}) if d["anno_fiscale"] else []


def voci_fiscali(d) -> dict:
    """{voce: centesimi}. Quasi sempre una, con None: vale l'importo del documento. Un attestato può servire per più voci, ognuna con il suo importo."""
    return {x["voce"]: x["cent"] for x in json.loads(d["voci_fiscali"])} or ({d["voce_fiscale"]: None} if d["voce_fiscale"] else {})


def _voci(m) -> dict:
    """La voce e le voci di una scheda: «voci_fiscali» è un elenco di {"voce", "importo"}, l'importo può mancare.
    Con «anno» l'importo vale solo per quell'anno, e la stessa voce può tornare con un altro anno."""
    voci = {}
    for x in m.get("voci_fiscali") or []:
        try:
            nome, importo = str(x["voce"] or "").strip()[:80], x.get("importo")
            cent = None if importo is None else int((Decimal(str(importo)) * 100).quantize(Decimal(1), ROUND_HALF_UP))
            anno = x.get("anno")
        except (KeyError, TypeError, AttributeError, ArithmeticError):
            raise Rifiutato("voci_fiscali non è valido: serve un elenco di voce e importo") from None
        if anno is not None and (type(anno) is not int or not 1990 <= anno <= 2100 or cent is None):
            raise Rifiutato("voci_fiscali non è valido: l'anno è un numero come 2025 e vuole il suo importo")
        if not nome or (nome, anno) in voci:
            raise Rifiutato("voci_fiscali non è valido: ogni voce va scritta una volta sola, o una volta per anno")
        voci[nome, anno] = cent
    prima = m.get("voce_fiscale") or next((v for v, _ in voci), None)
    if voci and prima not in {v for v, _ in voci}:
        raise Rifiutato("voce_fiscale deve essere una delle voci_fiscali")
    return {"voce_fiscale": prima, "voci_fiscali": json.dumps([{"voce": v, "cent": n} | ({"anno": a} if a else {}) for (v, a), n in voci.items()], ensure_ascii=False)}


def sha(contenuto: bytes) -> str:
    return hashlib.sha256(contenuto).hexdigest()


def trova(pl, testo, righe):
    """Le righe che contengono le parole: prima nell'ordine di Paperless, poi quelle che le hanno solo nella scheda."""
    ordine, parole = {p: i for i, p in enumerate(pl.cerca(testo))}, testo.casefold().split()
    for d in righe:
        fieno = " ".join(str(d[k] or "") for k in ("id", "titolo", "mittente", "tipo", "categoria", "riassunto", "parole", "riferimento", "persone", "animali")).casefold()
        if d["paperless_id"] not in ordine and all(p in fieno for p in parole):
            ordine[d["paperless_id"]] = len(ordine)
    return sorted((d for d in righe if d["paperless_id"] in ordine), key=lambda d: ordine[d["paperless_id"]])


def tipo_file(contenuto: bytes):
    return next((t for t, inizi in AMMESSI.items() if contenuto.startswith(inizi)), None)


def da_scheda(m: dict) -> dict:
    imp = m.get("importo")
    return {"titolo": (m.get("titolo") or "Senza titolo")[:128], "data": m.get("data"), "mittente": m.get("mittente"), "tipo": m.get("tipo"),
            "importo_cent": None if imp is None else int((Decimal(str(imp)) * 100).quantize(Decimal(1), ROUND_HALF_UP)), "valuta": m.get("valuta"),
            "scadenza": m.get("scadenza"), "anno_riferimento": m.get("anno_riferimento"), "iban": m.get("iban"), "riferimento": m.get("riferimento"),
            "riassunto": m.get("riassunto"), "parole": json.dumps(sorted(set(m.get("parole_chiave") or [])), ensure_ascii=False)}



def _valore(k, x):
    """Il valore come resta dopo il giro in Paperless, che accorcia i testi e non distingue maiuscole nei nomi."""
    v = x.get(k)
    if k == "importo_cent":  # importo e valuta vanno insieme: senza importo la valuta non resta
        return None if v is None else (v, x.get("valuta") or "CHF")
    if k == "parole":
        return sorted({t.strip()[:128].casefold() for t in json.loads(v or "[]") if t and t.strip()})
    if isinstance(v, str):
        v = v.strip() if k == "riassunto" else v.strip()[:128].casefold() if k in ("mittente", "tipo") else v.strip()[:128]
    return v or None


def confronta(d, s: dict):
    """I campi in cui scheda e portale sono diversi: (da applicare, corretti dall'utente, dubbi).
    Se il portale ha ancora il valore dell'ultima scheda ricevuta, nessuno l'ha toccato e vale quella nuova. Se quel valore non si conosce, è un dubbio."""
    d, applica, corretti, dubbi = dict(d), [], [], []
    base = json.loads(d["scheda"] or "{}")
    for k in DESCRITTIVI:
        if k != "valuta" and _valore(k, d) != _valore(k, s):
            (dubbi if k not in base else applica if _valore(k, base) == _valore(k, d) else corretti).append(k)
    return applica, corretti, dubbi


def _giorno_pagato(v):
    """La data letta sul foglio. Se è sbagliata o nel futuro non si usa: meglio pagata senza data che nell'anno fiscale sbagliato."""
    try:
        g = date.fromisoformat(v or "")
    except (TypeError, ValueError):
        return None
    return g.isoformat() if g <= date.today() else None


def dal_modello(c, m: dict, d=None) -> dict:
    """Persone e uso fiscale stanno solo nel portale. Una scelta fatta dal proprietario resta com'è."""
    from . import clinica, persone, rimborsi  # qui dentro: usano Rifiutato di questo modulo
    k = {} if d is not None and d["persone_mano"] else {"persone": json.dumps(persone.nomi_esterni(c, persone.norma(m.get("persone"), persone.famiglia(c))), ensure_ascii=False),
                                                                "animali": json.dumps(persone.nomi_animali(c, m.get("animali")), ensure_ascii=False)}
    if (d is None or not d["pagato_mano"]) and ("pagato" in m or "pagato_il" in m):  # null vuol dire «non si sa»: la fattura resta aperta
        giorno = _giorno_pagato(m.get("pagato_il"))
        k |= {"pagato": giorno, "pagato_si": int(bool(m.get("pagato") or giorno))}
    k["rimborsi"] = json.dumps(rimborsi.leggi(m.get("rimborso")))
    k |= {"immagini_mediche": json.dumps(clinica.norma_immagini(m.get("immagini_mediche")), ensure_ascii=False), "clinica": json.dumps(clinica.norma(m.get("clinica")), ensure_ascii=False)}
    if (d is None or not d["quota_mano"]) and ("quota" in m or "paga_altro" in m):  # spesa in comune con chi non è in famiglia
        q = m.get("quota")
        k |= {"quota_cent": None if q is None else int((Decimal(str(q)) * 100).quantize(Decimal(1), ROUND_HALF_UP)), "paga_altro": int(bool(m.get("paga_altro")))}
    if d is None or not d["fiscale_mano"]:
        f, anno = m.get("fiscale"), m.get("anno_fiscale")
        k |= {"fiscale": None if f is None else int(bool(f)), "anno_fiscale": anno if f and isinstance(anno, int) else None, **(_voci(m) if f else {"voce_fiscale": None, "voci_fiscali": "[]"}),
              "altri_anni_fiscali": json.dumps(sorted({a for a in m.get("altri_anni_fiscali") or [] if type(a) is int and 1990 <= a <= 2100} - {anno}) if f and isinstance(anno, int) else []),
              "motivo_fiscale": m.get("motivo_fiscale"), "genere_fiscale": g if (g := m.get("genere_fiscale")) in ("entrata", "prova", "spesa") else None, "regole_fiscali": m.get("regole_fiscali"), "fiscale_da_confermare": int(bool(m.get("fiscale_da_confermare")))}
    return k


class Archivio:
    def __init__(self, c, paperless):
        self.c, self.pl = c, paperless
        self.resoconto = {}  # che cosa ha cambiato l'ultima scheda importata, e che cosa no
        self.rimanda, self._da_rifare = False, False  # con molti documenti insieme i collegamenti si ricalcolano una volta sola, alla fine

    # ---------- letture ----------
    def prendi(self, id_):
        return self.c.execute("SELECT * FROM documento WHERE id=?", (id_,)).fetchone()

    def _aggiorna(self, id_, da_paperless=False, **k):
        k["modificato"] = db.iso()
        invio = "" if da_paperless else ",da_inviare=da_inviare+1"
        with db.insieme(self.c):
            self.c.execute(f"UPDATE documento SET {','.join(f'{x}=?' for x in k)}{invio} WHERE id=?", (*k.values(), id_))
            self._solleciti(k)
        return self.prendi(id_)

    def _solleciti(self, cambiati):
        from . import acquisti, solleciti  # qui dentro: solleciti usa Rifiutato di questo modulo
        if {"stato", "tipo", "mittente", "importo_cent", "valuta", "data", "titolo", "riassunto", "categoria"} & cambiati.keys():
            if self.rimanda:
                self._da_rifare = True
                return
            solleciti.collega(self.c)
            acquisti.collega(self.c)

    def rifai(self):
        """Chiude una serie di modifiche fatte con «rimanda»."""
        rifare, self.rimanda, self._da_rifare = self._da_rifare, False, False
        if rifare:
            with db.insieme(self.c):
                self._solleciti({"stato": None})

    def _aperta(self, id_):
        return self.c.execute("SELECT * FROM richiesta WHERE documento=? AND stato='aperta'", (id_,)).fetchone()

    # ---------- Paperless ----------
    def gruppi(self, d):
        """Chi vede il documento in Paperless. È la seconda barriera, oltre al controllo dell'MCP."""
        g = lambda n: int(db.leggi_impostazione(self.c, f"gruppo_{n}"))
        if d["stato"] != "archiviato" or d["da_verificare"]:
            return [g("proprietari")]
        return [g("proprietari"), g("agenti_medici") if medico(d) else g("agenti")]

    def pubblica(self, d):
        """Porta in Paperless dati e permessi. I permessi per primi: nel dubbio il documento resta chiuso."""
        with BLOCCO:
            d = self.prendi(d["id"])
            self.pl.permessi(d["paperless_id"], self.gruppi(d), [int(db.leggi_impostazione(self.c, "gruppo_proprietari"))])
            servizio = [e for e, si in ((VERIFICARE, d["da_verificare"]), (ATTESA, d["stato"] == "attesa"), (CESTINO, d["stato"] == "cestino")) if si]
            x = self.pl.modifica(d["paperless_id"], self.pl.corpo(d, servizio))
            if d["data"] is None:
                self.c.execute("UPDATE documento SET data_finta=? WHERE id=?", ((x["created"] or "")[:10], d["id"]))
            self.c.execute("UPDATE documento SET da_inviare=0 WHERE id=? AND da_inviare=?", (d["id"], d["da_inviare"]))

    def cambia(self, id_, **k):
        """Prima si riprendono le correzioni fatte in Paperless, poi si scrive: altrimenti la scheda vecchia le cancellerebbe."""
        with BLOCCO:
            self.rinfresca_uno(id_)
            self.pubblica(self._aggiorna(id_, **k))

    # ---------- dal PC ----------
    def importa(self, m: dict, pdf: bytes | None) -> str:
        from . import salute  # qui dentro: usa Rifiutato di questo modulo
        id_ = m["id"]
        impronta = sha(json.dumps(m, sort_keys=True, ensure_ascii=False).encode())
        d, self.resoconto = self.prendi(id_), {}
        if d and d["impronta"] == impronta and d["stato"] != "mancante" and pdf is None:
            return "invariato"
        if pdf is not None and (tipo_file(pdf) != "application/pdf" or sha(pdf) != m["sha256"]):
            raise Rifiutato("il PDF non corrisponde alla scheda")
        if d is None:
            return self._nuovo(m, pdf, impronta)
        campi = {"impronta": impronta}
        if pdf is not None and m["sha256"] != d["sha256"]:
            self.pl.nuova_versione(d["paperless_id"], f"{id_}.pdf", pdf)
            campi["sha256"] = m["sha256"]
        elif m["sha256"] != d["sha256"]:
            raise Rifiutato("manca il PDF nuovo")
        with BLOCCO:
            self.rinfresca_uno(id_)
            with db.transazione(self.c):
                # Paperless può metterci due minuti: si riparte dalla riga di adesso, con le scelte fatte intanto dall'utente.
                prima = self.prendi(id_)
                nuovi = self._dalla_scheda(m, prima)
                self.resoconto["applicati"] = sorted(k for k, v in nuovi.items() if k not in ("scheda", "messaggio") and prima[k] != v)
                d = self._aggiorna(id_, **campi | nuovi)
                salute.registra_verificate(self.c, id_)
            self.pubblica(d)
        return "aggiornato"

    def _dalla_scheda(self, m, d):
        """La scheda nuova vale per tutto, tranne che per i campi corretti dall'utente. Quello che non viene applicato finisce nel resoconto."""
        campi, non_letto, s = dal_modello(self.c, m, d), "non è riuscito a leggere" in d["motivi"], da_scheda(m)
        letto_ora = not json.loads(d["parole"]) and not d["riassunto"] and non_letto and m.get("riassunto")
        if d["scheda"] is None and letto_ora:  # la prima scheda era vuota
            d = dict(d) | {"scheda": json.dumps(dict.fromkeys(DESCRITTIVI) | {"titolo": NON_LETTO, "tipo": "Altro", "parole": "[]"})}
        applica, corretti, dubbi = confronta(d, s)
        campi |= {k: s[k] for k in applica} | ({"valuta": s["valuta"]} if "importo_cent" in applica else {})
        campi["scheda"] = json.dumps({k: v for k, v in s.items() if k not in dubbi}, ensure_ascii=False)
        a_mano = [k for k, v in dal_modello(self.c, m).items() if k not in campi and d[k] != v]
        self.resoconto = {"corretti_a_mano": sorted(corretti + a_mano), "dubbi": dubbi}
        if letto_ora:
            campi["motivi"] = json.dumps(m.get("motivi_verifica") or [], ensure_ascii=False)
            if d["da_verificare"]:
                campi["da_verificare"] = int(m.get("da_verificare", True))
        if m.get("doppione_di"):
            campi["doppione_di"] = m["doppione_di"]
        if not self._aperta(d["id"]):
            # Un documento con codici o password resta protetto: la protezione cade solo uscendo da Salute o dopo una prima lettura mancata.
            resta = d["sensibile"] and d["area"] != "Salute" and not non_letto
            campi |= {"area": m["area"], "categoria": m["categoria"], "sensibile": int(bool(m.get("sensibile", True) or resta)),
                      "stato": "cestino" if m["percorso"].startswith("_cestino/") else "archiviato", "messaggio": None}
        return campi

    def _nuovo(self, m, pdf, impronta):
        from . import salute
        if pdf is None:
            raise Rifiutato("manca il PDF")
        base = da_scheda(m)
        comuni = {"stato": "archiviato", "area": m["area"], "categoria": m["categoria"], "lingua": m.get("lingua"),
                  "sensibile": int(m.get("sensibile", True)), "da_verificare": int(m.get("da_verificare", True)),
                  "motivi": json.dumps(m.get("motivi_verifica") or [], ensure_ascii=False), "sha256": m["sha256"],
                  "sha_origine": (m.get("origine") or {}).get("sha256"), "impronta": impronta, "messaggio": None, "scheda": json.dumps(base, ensure_ascii=False)}
        provvisorio = comuni["sha_origine"] and self.c.execute(
            "SELECT * FROM documento WHERE stato IN ('attesa','errore') AND sha_origine=?", (comuni["sha_origine"],)).fetchone()
        if provvisorio:
            # Le correzioni fatte mentre il file era in attesa vincono sulla scheda del PC.
            self.rinfresca_uno(provvisorio["id"])
            self.pl.nuova_versione(provvisorio["paperless_id"], f"{m['id']}.pdf", pdf)
            provvisorio = self.prendi(provvisorio["id"])
            prima = json.loads(provvisorio["caricato"])
            base |= {k: provvisorio[k] for k in DESCRITTIVI if provvisorio[k] != prima[k]}
            comuni |= dal_modello(self.c, m, provvisorio)
            d = self._aggiorna(provvisorio["id"], id=m["id"], caricato=None, **base, **comuni) or self.prendi(m["id"])
        else:
            nome = f"{m['id']}.pdf"
            pid = self.pl.rimasto(nome, pdf) or self.pl.carica(nome, pdf, base["titolo"], base["data"])
            k = {"id": m["id"], "paperless_id": pid, "aggiunto": db.iso(), "modificato": db.iso(), **base, **comuni, **dal_modello(self.c, m)}
            with db.insieme(self.c):  # o entra tutto, o il PC lo rimanda
                self.c.execute(f"INSERT INTO documento({','.join(k)}) VALUES({','.join('?' * len(k))})", tuple(k.values()))
                self._solleciti(k)
            d = self.prendi(m["id"])
        salute.registra_verificate(self.c, m["id"])
        # Un file NUOVO-… è un doppione che il proprietario ha detto essere un altro documento: non si chiede di nuovo.
        if not (m.get("origine") or {}).get("file", "").startswith("NUOVO-"):
            self.c.execute("UPDATE documento SET doppione_di=? WHERE id=?", (m.get("doppione_di") or self._gemello(d), m["id"]))
        self.pubblica(d)
        return "nuovo"

    def _gemello(self, d):
        """Seconda rete, oltre al controllo del PC: stesso mittente, tipo, giorno e importo. È solo una domanda per il proprietario."""
        if not d["mittente"] or not d["data"] or not d["tipo"]:
            return None
        for x in self.c.execute("""SELECT * FROM documento WHERE id<>? AND id LIKE 'DOC-%' AND stato IN ('archiviato','mancante') AND data=? AND tipo=?
                                   AND importo_cent IS ? AND valuta IS ? ORDER BY id""", (d["id"], d["data"], d["tipo"], d["importo_cent"], d["valuta"])):
            diverse = lambda k: d[k] and x[k] and d[k] != x[k]
            persone = [set(json.loads(y["persone"])) | {f"animale {a}" for a in json.loads(y["animali"])} for y in (d, x)]
            if (x["mittente"] or "").casefold() == d["mittente"].casefold() and not diverse("riferimento") and not (all(persone) and persone[0] != persone[1]) \
                    and (d["importo_cent"] is not None or x["titolo"].casefold() == d["titolo"].casefold()):
                return x["id"]
        return None

    # ---------- doppioni ----------
    def ricevi_doppione(self, m: dict, pdf: bytes):
        """Un documento che il PC non ha archiviato perché c'era già. Il PDF resta qui finché il proprietario non l'ha visto."""
        if not tipo_file(pdf) or not self.prendi(m["doppione_di"]):
            raise Rifiutato("doppione non valido")
        self.c.execute("INSERT OR IGNORE INTO doppione(nome,documento,titolo,data,mittente,motivo,pdf,trovato) VALUES(?,?,?,?,?,?,?,?)",
                       (m["file"], m["doppione_di"], (m.get("titolo") or m["file"])[:128], m.get("data"), m.get("mittente"), (m.get("motivo") or "")[:300], pdf, m.get("trovato_il") or db.iso()))
        s = (m.get("origine") or {}).get("sha256")
        d = s and self.c.execute("SELECT * FROM documento WHERE stato='attesa' AND sha_origine=?", (s,)).fetchone()
        if d:
            self.cambia(d["id"], stato="cestino", messaggio="Era già in archivio, quindi non è stato aggiunto un'altra volta")

    def scegli_doppione(self, n: int, diverso: bool):
        """Visto: il PDF in più non serve qui. Diverso: il PC lo riprende e lo archivia come documento nuovo."""
        if not self.c.execute("UPDATE doppione SET stato=?, pdf=CASE WHEN ? THEN pdf END WHERE id=? AND stato='nuovo'", ("riprendi" if diverso else "visto", diverso, n)).rowcount:
            raise Rifiutato("Hai già risposto per questo documento")

    def diverso(self, id_):
        d = self.prendi(id_)
        self.c.execute("UPDATE documento SET doppione_scelto=1 WHERE id=?", (id_,))
        if d["da_verificare"] and len(json.loads(d["motivi"])) <= 1:
            self.verificato(id_)  # l'unico dubbio era questo

    def mancanti(self, presenti: list[str]):
        """Segnala i documenti spariti dal PC. Non cancella mai."""
        presenti = set(presenti)
        spariti = [r["id"] for r in self.c.execute("SELECT id FROM documento WHERE stato='archiviato'") if r["id"] not in presenti]
        for i in spariti:
            self._aggiorna(i, stato="mancante", messaggio="Il PDF non è più nella cartella dell'archivio")
        return spariti

    def chiudi_richiesta(self, numero, riuscita, messaggio=None):
        r = self.c.execute("SELECT * FROM richiesta WHERE id=? AND stato='aperta'", (numero,)).fetchone()
        if not r:
            raise Rifiutato("richiesta già chiusa")
        self.c.execute("UPDATE richiesta SET stato=?, messaggio=?, chiusa=? WHERE id=?",
                       ("fatta" if riuscita else "errore", messaggio, db.iso(), numero))
        if not riuscita:
            # Impronta azzerata: la prossima scheda in arrivo riporta area e stato a quelli veri del PC.
            self._aggiorna(r["documento"], impronta=None, messaggio=f"Il PC non è riuscito a spostarlo: {messaggio}")

    def esito_ingresso(self, id_, messaggio):
        d = self.prendi(id_)
        if d and d["stato"] == "attesa":
            self._aggiorna(id_, stato="errore", messaggio=messaggio)

    # ---------- dal proprietario ----------
    def aggiungi(self, nome: str, contenuto: bytes):
        if not tipo_file(contenuto):
            raise Rifiutato("Formato non ammesso: usa PDF, JPEG, PNG o TIFF")
        s = sha(contenuto)
        gia = self.c.execute("SELECT * FROM documento WHERE sha256=? OR sha_origine=? ORDER BY id DESC", (s, s)).fetchone()
        if gia and gia["id"].startswith("ATT-") and gia["stato"] in ("errore", "cestino"):
            # Un altro tentativo sullo stesso documento, con un codice nuovo perché il PC lo consideri di nuovo.
            nuovo = f"ATT-{uuid.uuid4().hex[:12]}"
            self._aggiorna(gia["id"], id=nuovo, stato="attesa", messaggio=None)
            self.pubblica(self.prendi(nuovo))
            return nuovo
        if gia:
            raise Rifiutato(f"c'è già, non l'ho aggiunto di nuovo. È «{gia['titolo']}»" + (", nel cestino" if gia["stato"] == "cestino" else ""))
        titolo = nome.rsplit(".", 1)[0].strip()[:128] or "Senza titolo"
        pid = self.pl.carica(nome, contenuto, titolo)
        letto = self.pl.leggi(self.pl.documento(pid))
        id_ = f"ATT-{uuid.uuid4().hex[:12]}"
        k = {"id": id_, "paperless_id": pid, "stato": "attesa", **letto, "sha_origine": s,
             "caricato": json.dumps(letto, ensure_ascii=False), "aggiunto": db.iso(), "modificato": db.iso()}
        self.c.execute(f"INSERT INTO documento({','.join(k)}) VALUES({','.join('?' * len(k))})", tuple(k.values()))
        self.pubblica(self.prendi(id_))
        return id_

    def _chiedi(self, id_, azione, area=None, categoria=None):
        d = self.prendi(id_)
        if not d or not d["id"].startswith("DOC-"):
            raise Rifiutato("Il documento non è ancora archiviato")
        with db.transazione(self.c):
            self.c.execute("DELETE FROM richiesta WHERE documento=? AND stato='aperta'", (id_,))
            self.c.execute("INSERT INTO richiesta(documento,azione,area,categoria,creata) VALUES(?,?,?,?,?)",
                           (id_, azione, area or d["area"], categoria or d["categoria"], db.iso()))
        return d

    def sposta(self, id_, area, categoria):
        if categoria not in AREE.get(area, []):
            raise Rifiutato("Area o categoria sconosciuta")
        self._chiedi(id_, "sposta", area, categoria)
        # Un documento con codici o password resta protetto ovunque; tra «Altre persone» anche uno medico, fuori da Salute.
        d = self.prendi(id_)
        resta = d["sensibile"] and d["area"] != "Salute"
        medico_altrui = "Altre persone" in (area, d["area"]) and medico(d)
        self.cambia(id_, area=area, categoria=categoria, sensibile=int(bool(area == "Salute" or resta or medico_altrui)))

    def verificato(self, id_):
        d = self.prendi(id_)
        if not d or d["stato"] != "archiviato":
            raise Rifiutato("Il documento non è ancora archiviato")
        if d["da_verificare"] and d["categoria"] in AREE.get(d["area"], []) and not self._aperta(id_):
            self._chiedi(id_, "sposta")  # il PDF esce da "99 Da verificare"
        self.cambia(id_, da_verificare=0, motivi="[]")

    def cestina(self, id_):
        d = self.prendi(id_)
        # Un file che il PC non è riuscito ad archiviare esiste solo qui: non c'è niente da spostare.
        if not (d and d["stato"] == "errore"):
            self._chiedi(id_, "cestina")
        self.cambia(id_, stato="cestino")

    def ripristina(self, id_):
        if id_.startswith("ATT-") and self.prendi(id_):
            return self.cambia(id_, stato="errore")
        self._chiedi(id_, "ripristina")
        self.cambia(id_, stato="archiviato")

    # ---------- modifiche fatte in Paperless ----------
    def _nomi_cambiati(self):
        """Rinominare un mittente, un tipo o un'etichetta in Paperless non segna i documenti come modificati."""
        prima = json.loads(db.leggi_impostazione(self.c, "nomi", "{}"))
        ora = {g: self.pl.nomi(g) for g in ("correspondents", "document_types", "tags")}
        if ora == prima:
            return
        cambi = {g: {n: ora[g][i] for i, n in prima.get(g, {}).items() if i in ora[g] and ora[g][i] != n} for g in ora}
        with BLOCCO:
            for d in self.c.execute("SELECT * FROM documento").fetchall() if any(cambi.values()) else ():
                parole = [cambi["tags"].get(p, p) for p in json.loads(d["parole"])]
                nuovi = {"mittente": cambi["correspondents"].get(d["mittente"], d["mittente"]), "tipo": cambi["document_types"].get(d["tipo"], d["tipo"]),
                         "parole": json.dumps(sorted(parole), ensure_ascii=False)}
                nuovi = {k: v for k, v in nuovi.items() if v != d[k]}
                if nuovi:
                    # Se il tipo nuovo cambia chi può vedere il documento, i permessi vanno rimandati a Paperless.
                    self._aggiorna(d["id"], da_paperless=medico(d) == medico(dict(d) | nuovi), **nuovi)
        db.scrivi_impostazione(self.c, "nomi", json.dumps(ora, ensure_ascii=False))

    def rinfresca(self):
        self._nomi_cambiati()
        for r in self.c.execute("SELECT * FROM documento WHERE da_inviare>0").fetchall():
            try:
                self.pubblica(r)
            except ErrorePaperless as e:
                log.warning("%s non inviato a Paperless: %s", r["id"], e)
        da = db.leggi_impostazione(self.c, "rinfrescato")
        n = 0
        ultimo = da
        for x in self.pl.modificati(da):
            ultimo = max(ultimo or "", x["modified"])
            n += self._riporta(self.c.execute("SELECT * FROM documento WHERE paperless_id=?", (x["id"],)).fetchone(), x)
        if ultimo:
            db.scrivi_impostazione(self.c, "rinfrescato", ultimo)
        return n

    def rinfresca_uno(self, id_):
        d = self.prendi(id_)
        self._riporta(d, self.pl.documento(d["paperless_id"]))

    def _riporta(self, d, x):
        if d is None:
            return 0
        with BLOCCO:
            d = self.prendi(d["id"])
            if d["da_inviare"]:
                # Paperless non ha ancora tutti i dati del portale: rileggerlo adesso li cancellerebbe.
                return 0
            nuovi = self._diversi(d, x)
            if nuovi:
                x = self.pl.documento(d["paperless_id"])
                nuovi = self._diversi(d, x)
            medico_prima = medico(d)
            if nuovi:
                d = self._aggiorna(d["id"], da_paperless=True, **nuovi)
            v = {self.pl.nome_di("custom_fields", f["field"]): f["value"] for f in x["custom_fields"]}
            if (v.get("Area"), v.get("Categoria"), v.get("ID archivio")) != (d["area"], d["categoria"], d["id"]) or medico(d) != medico_prima:
                self.pubblica(d)
            return int(bool(nuovi))

    def _diversi(self, d, x):
        return {k: v for k, v in self.pl.leggi(x).items() if d[k] != v and not (k == "data" and d[k] is None and v == d["data_finta"])}
