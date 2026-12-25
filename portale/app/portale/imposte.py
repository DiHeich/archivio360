"""Documenti utili alla dichiarazione d'imposta. Le regole cambiano ogni anno: un file per anno in scansione/regole_fiscali, mandato qui dal PC."""
import csv
import io
import json
import re
import zipfile
from collections import Counter
from datetime import date

from . import costi, db, panoramica, persone
from .archivio import Rifiutato, anni_fiscali, voci_fiscali


def _testi(x):
    """Testo o elenco, nel file possono esserci entrambi."""
    return [str(y)[:600] for y in (x if isinstance(x, list) else [x])[:20]] if x and x is not True else []


def ricevi_regole(c, r):
    """Le regole di un anno, dal file del programma di archiviazione."""
    try:
        voci = [{"nome": str(v["nome"])[:80], "spiegazione": str(v.get("spiegazione") or "")[:600], "atteso": bool(v.get("atteso")), "per": str(v.get("per") or v.get("ambito") or "")[:200],
                 "documenti_attesi": _testi(v.get("documenti_attesi")), "limiti": _testi(v.get("limiti")), "fonti": _testi(v.get("fonti")), "da_verificare": _testi(v.get("da_verificare")),
                 "regola_anno": " ".join(_testi(v.get("regola_anno"))), "conta_il_pagamento": v["conta_il_pagamento"] is True if "conta_il_pagamento" in v else bool(re.search("pagat|pagament", str(v.get("regola_anno") or ""), re.I))} for v in r["voci"][:100]]
        pulite = {"anno": int(r["anno"]), "versione": int(r["versione"]), "nota": str(r.get("nota") or "")[:2000], "voci": voci,
                  "provvisorie": r["provvisorie"] is not False if "provvisorie" in r else int(r["anno"]) > 2025 or int(r["versione"]) < 1}  # dal 2026 il file deve dire "provvisorie": false: nel dubbio non sono definitive
    except (KeyError, TypeError, ValueError, AttributeError):
        raise Rifiutato("Il file delle regole fiscali non è valido") from None
    db.scrivi_impostazione(c, f"regole:{pulite['anno']}", json.dumps(pulite, ensure_ascii=False))


def anni_con_regole(c):
    return [int(r[0][7:]) for r in c.execute("SELECT chiave FROM impostazione WHERE chiave LIKE 'regole:%'")]


def regole(c, anno):
    """Le regole di quell'anno. Se mancano, le più vicine, con esatte=False: vanno aggiornate prima di dichiarare."""
    tutte = {int(r["chiave"][7:]): r["valore"] for r in c.execute("SELECT * FROM impostazione WHERE chiave LIKE 'regole:%'")}
    if not tutte:
        return {"anno": None, "versione": 0, "nota": "", "voci": [], "esatte": False, "provvisorie": True}
    quale = min(tutte, key=lambda a: (abs(a - anno), -a))
    r = json.loads(tutte[quale])
    r = {"provvisorie": r["versione"] < 1} | r | {"esatte": quale == anno}
    if not r["esatte"]:  # i nomi delle voci valgono anche per un altro anno, gli importi no
        r["voci"] = [v | {"limiti": []} for v in r["voci"]]
    return r


def scegli(c, id_, fiscale, anno=None, voce=None, altri=None):
    """Decisione del proprietario: vale più della scheda e non viene più cambiata dal modello. Senza «altri», chi cambia solo la voce non perde gli altri anni. Chi conferma una delle voci di un attestato non perde le altre."""
    d = c.execute("SELECT * FROM documento WHERE id=?", (id_,)).fetchone()
    if not d:
        raise Rifiutato("Questo documento non esiste")
    altri_anni = []
    if fiscale:
        try:
            anno = int(anno)
        except (TypeError, ValueError):
            raise Rifiutato("Scegli l'anno fiscale") from None
        if not 1990 <= anno <= date.today().year + 1:
            raise Rifiutato("L'anno fiscale non è valido")
        altri_anni = (anni_fiscali(d) if anno in anni_fiscali(d) else []) if altri is None else [int(a) for a in re.findall(r"\d+", altri)]
        if any(not 1990 <= a <= date.today().year + 1 for a in altri_anni):
            raise Rifiutato("Uno degli altri anni non è valido")
        if voce and voce not in {v["nome"] for v in regole(c, anno)["voci"]}:
            raise Rifiutato("Scegli una voce dall'elenco")
    c.execute("UPDATE documento SET fiscale=?, anno_fiscale=?, altri_anni_fiscali=?, voce_fiscale=?, voci_fiscali=?, fiscale_mano=1, fiscale_da_confermare=0 WHERE id=?",
              (int(bool(fiscale)), anno if fiscale else None, json.dumps(sorted(set(altri_anni) - {anno})), (voce or None) if fiscale else None, d["voci_fiscali"] if fiscale and voce in voci_fiscali(d) else "[]", id_))


def escluse(c, anno):
    """Voci attese che per quell'anno non riguardano il proprietario."""
    r = c.execute("SELECT valore FROM impostazione WHERE chiave=?", (f"voci_escluse:{anno}",)).fetchone()
    return set(json.loads(r["valore"])) if r else set()


def riguarda(c, anno, voce, si):
    if voce not in {v["nome"] for v in regole(c, anno)["voci"]}:
        raise Rifiutato("Questa voce non esiste")
    db.scrivi_impostazione(c, f"voci_escluse:{anno}", json.dumps(sorted(escluse(c, anno) - {voce} if si else escluse(c, anno) | {voce}), ensure_ascii=False))


def complete(c, anno):
    """Voci per cui il proprietario ha detto che i documenti ci sono tutti. Un documento solo non basta a saperlo: può mancarne uno per un'altra persona o un'altra banca."""
    return set(json.loads(db.leggi_impostazione(c, f"voci_complete:{anno}", "[]")))


def completa(c, anno, voce, si):
    if voce not in {v["nome"] for v in regole(c, anno)["voci"]}:
        raise Rifiutato("Questa voce non esiste")
    db.scrivi_impostazione(c, f"voci_complete:{anno}", json.dumps(sorted(complete(c, anno) | {voce} if si else complete(c, anno) - {voce}), ensure_ascii=False))


def anno_pagato(c, d):
    """L'anno in cui la spesa è stata pagata, se si vede: segnata dal proprietario o trovata nei movimenti."""
    m = None if d["pagato"] and d["pagato_si"] else panoramica.pagamento(c, d)
    data = m["data"] if m else d["pagato"] if d["pagato_si"] else None  # un pagamento solo programmato non è ancora avvenuto
    return int(data[:4]) if data else None


SOLO_ENTRATE = {"Salario", "Rendite e indennità", "Capitali di previdenza", "Affitti incassati", "Vendita energia solare", "Altri redditi", "Eredità e donazioni", "Vincite"}
SENZA_DEDUZIONE = {"Attività indipendente", "Alimenti", "Atti fiscali"}  # qui un'entrata non riduce una deduzione
# Le schede senza «genere_fiscale» lo dicono a parole, sempre con le stesse frasi.
ENTRATA = re.compile(r"\bun'entrata\b|^entrata d|\b(?:sussidio|contributo) riduce\b|\briduzione abbassa\b|\brestano [A-Z]{3} [\d'.’]+ a favore\b", re.I)
PROVA = re.compile(r"\bnon va sommat[ao]\b", re.I)


def genere(d):
    """«entrata», «prova» di un pagamento già contato con la sua fattura, oppure «spesa»."""
    if d["genere_fiscale"]:
        return d["genere_fiscale"]
    testi = (d["motivo_fiscale"] or "").replace("’", "'"), (d["riassunto"] or "").replace("’", "'")
    return "prova" if PROVA.search(testi[0]) else "entrata" if any(ENTRATA.search(t) for t in testi) else "spesa"


RESTA_VALIDA = "Valore dell'immobile"  # una stima vale finché non ne arriva una nuova


def _fondi(d):
    return set(re.findall(r"\bfondo\s+(?:n\.?\s*)?(\d+)", f"{d['titolo']} {d['parole']}".casefold()))


def ancora_validi(fiscali, anno):
    """Stime di anni prima che valgono ancora. Le sostituisce solo un documento dello stesso tipo, per lo stesso fondo e di un anno più recente:
    una cartella ipotecaria non sostituisce una stima. Se il fondo non è scritto, il documento resta."""
    stime = [d for d in fiscali if RESTA_VALIDA in voci_fiscali(d) and d["anno_fiscale"] and d["anno_fiscale"] <= anno]
    return [d for d in stime if anno not in anni_fiscali(d)
            and not any(x["tipo"] == d["tipo"] and _fondi(x) & _fondi(d) and x["anno_fiscale"] > d["anno_fiscale"] for x in stime)]


def ereditati(c, anno):
    return {d["id"] for d in ancora_validi(c.execute("SELECT * FROM documento WHERE fiscale=1 AND stato='archiviato'").fetchall(), anno)}


def _vicino(d, anno):
    """Senza anno fiscale il documento compare in ogni anno: la proposta resta quella del documento, non l'anno che è aperto."""
    suo = d["anno_riferimento"] or (d["data"] and int(d["data"][:4]))
    return anno if not suo or anno in (suo, suo - 1) else suo


def _in_voce(d, voce, anno):
    """Il documento come conta in quella voce e in quell'anno: con il suo importo, se è scritto. Se è scritto solo per un altro anno, resta da verificare."""
    importi = {x.get("anno"): x["cent"] for x in json.loads(d["voci_fiscali"]) if x["voce"] == voce}
    if anno not in anni_fiscali(d) and None not in importi:  # una stima che vale ancora porta il suo ultimo importo
        anno = max(importi, default=anno)
    cent = importi.get(anno, importi.get(None))
    manca = cent is None and any(importi)
    return d if cent is None and not manca else dict(d) | {"importo_cent": cent, "importo_da_verificare": manca, "quota_cent": None, "pagato_cent": None, "acquisti_cent": None, "fattura": None, "paga_altro": 0, "divisa": 0}


def dossier(c, anno, vede=lambda d: True, altri=False):
    """Tutto quello che serve per un anno: documenti per voce, voci attese ancora vuote, documenti da decidere con il motivo."""
    r, nostro, fuori_casa = regole(c, anno), persone.nostro(c), set()

    def visibile(d):
        if not vede(d):
            return False
        if altri or d["fiscale_mano"] == 1 or nostro(d):  # 2: scelto prima di darlo a chi non è in famiglia
            return True
        fuori_casa.add(d["id"])
        return False
    a_pagamento = {v["nome"] for v in r["voci"] if v["conta_il_pagamento"]}
    fiscali = [d for d in c.execute("SELECT * FROM documento WHERE fiscale=1 AND stato IN ('archiviato','mancante') ORDER BY data") if visibile(d)]
    validi = {d["id"] for d in ancora_validi(fiscali, anno)}
    docs = [d for d in fiscali if anno in anni_fiscali(d) or d["id"] in validi]
    nomi = {v["nome"] for v in r["voci"]}
    voci = [v | {"documenti": [_in_voce(d, v["nome"], anno) for d in docs if v["nome"] in voci_fiscali(d)]} for v in r["voci"]]
    sciolti = [d for d in docs if not voci_fiscali(d) or voci_fiscali(d).keys() - nomi]
    valutare = {}
    for d in fiscali:
        if d["fiscale_mano"] or not any(v in a_pagamento and n is None for v, n in voci_fiscali(d).items()) or d["anno_fiscale"] is None:
            continue
        pagato = anno_pagato(c, d)
        if pagato is None and anno in anni_fiscali(d):
            valutare[d["id"]] = dict(d) | {"perche": "Risulta pagata, ma manca la data: conta l'anno in cui è stata pagata." if d["pagato_si"] else f"Il pagamento è programmato per il {d['pagato'][8:]}.{d['pagato'][5:7]}.{d['pagato'][:4]}: conta l'anno in cui viene pagata." if d["pagato"] else "Conta l'anno in cui è stata pagata, ma il pagamento non si vede.", "anno_proposto": anno}
        elif pagato and pagato not in anni_fiscali(d) and anno in (pagato, *anni_fiscali(d)):
            valutare[d["id"]] = dict(d) | {"perche": f"Risulta pagata nel {pagato}: conta per quell'anno.", "anno_proposto": pagato}
    for d in c.execute("""SELECT * FROM documento WHERE stato='archiviato' AND fiscale_mano=0
                          AND (fiscale IS NULL OR fiscale_da_confermare=1 OR (fiscale=1 AND anno_fiscale IS NULL))
                          AND (coalesce(anno_fiscale, anno_riferimento, CAST(substr(data,1,4) AS INTEGER))=?1 OR EXISTS(SELECT 1 FROM json_each(altri_anni_fiscali) WHERE value=?1)
                               OR (fiscale=1 AND anno_fiscale IS NULL) OR (data IS NULL AND anno_riferimento IS NULL AND anno_fiscale IS NULL))
                          ORDER BY data""", (anno,)):
        if visibile(d):
            valutare.setdefault(d["id"], dict(d) | {"perche": ("Anno da confermare. " if d["fiscale"] and d["anno_fiscale"] is None else "") + (d["motivo_fiscale"] or "") or ("Il modello non è riuscito a leggerlo: aprilo e completa i dati." if "non è riuscito a leggere" in d["motivi"] else "Non ancora valutato." if d["fiscale"] is None else "Il modello non è sicuro."), "anno_proposto": anno if anno in anni_fiscali(d) else d["anno_fiscale"] or _vicino(d, anno)})
    fuori, fam = escluse(c, anno), persone.famiglia(c)
    attese = [v for v in voci if v["atteso"] and v["nome"] not in fuori]
    for v in voci:
        v["totali"], v["ricevuti"], v["prove"], v["persone"] = {}, {}, 0, {}
        v["riduce"] = v["nome"] not in SENZA_DEDUZIONE
        citati = {n for d in v["documenti"] for n in json.loads(d["persone"])}
        for d in v["documenti"]:
            chi = persone.brevi(json.loads(d["persone"]), fam).replace(", ", " e ") or "Persona non indicata"
            v["persone"][chi] = v["persone"].get(chi, 0) + 1
            che = "spesa" if v["nome"] in SOLO_ENTRATE else genere(d)
            if d["importo_cent"] is not None and che == "prova":
                v["prove"] += 1
            elif d["importo_cent"] is not None:
                k, somma = d["valuta"] or "CHF", v["ricevuti" if che == "entrata" else "totali"]
                qui = d["fattura"] in {x["id"] for x in v["documenti"]}  # il sollecito ripete la fattura: si aggiungono solo le sue spese, se pagate
                somma[k] = somma.get(k, 0) + ((d["spese_cent"] if d["pagato_si"] else 0) if qui else costi.mio(dict(d) | {"fattura": None}))
        if v["per"] == "persona" and v["documenti"]:  # marito e moglie dichiarano insieme: si vede subito se manca il documento di uno dei due
            v["persone"] |= {f["breve"]: 0 for f in persone.attivi(fam) if not f["figlio"] and f["nome"] not in citati}
    fatte = complete(c, anno)
    piene = [v for v in attese if v["documenti"]]
    di_altri = sum(d["id"] in fuori_casa and anno in anni_fiscali(d) for d in c.execute("SELECT id, anno_fiscale, altri_anni_fiscali FROM documento WHERE fiscale=1"))
    return {"validi": validi, "di_altri": di_altri, "complete": [v for v in piene if v["nome"] in fatte], "aperte": [v for v in piene if v["nome"] not in fatte], "anno": anno, "regole": r, "voci": voci, "sciolti": sciolti, "valutare": list(valutare.values()), "quanti": len(docs),
            "attese": len(attese), "trovate": sum(bool(v["documenti"]) for v in attese), "escluse": [v["nome"] for v in voci if v["atteso"] and v["nome"] in fuori], "mancano": [v for v in attese if not v["documenti"]]}


def anni(c):
    """L'anno da dichiarare è quello chiuso per ultimo; gli altri compaiono se ci sono documenti segnati o da decidere."""
    q = {r[0] for r in c.execute("""SELECT DISTINCT coalesce(anno_fiscale, anno_riferimento, CAST(substr(data,1,4) AS INTEGER)) FROM documento
                                    WHERE stato IN ('archiviato','mancante') AND (fiscale=1 OR (fiscale IS NULL AND fiscale_mano=0))""") if r[0]}
    q |= {a for d in c.execute("SELECT * FROM documento WHERE fiscale=1 AND stato IN ('archiviato','mancante')") for a in anni_fiscali(d)}
    return sorted(q | {date.today().year - 1, date.today().year}, reverse=True)


def segnati(c):
    """Quanti documenti sono segnati per ogni anno, come li conta la pagina di quell'anno."""
    nostro = persone.nostro(c)
    docs = [d for d in c.execute("SELECT * FROM documento WHERE fiscale=1 AND anno_fiscale IS NOT NULL AND stato IN ('archiviato','mancante')") if d["fiscale_mano"] == 1 or nostro(d)]
    return Counter(a for d in docs for a in anni_fiscali(d)) + Counter({a: len(ancora_validi(docs, a)) for a in anni(c)})


def pacchetto(c, pl, anno):
    """Uno zip con una cartella per voce e un indice."""
    d_ = dossier(c, anno)
    pulito = lambda t: re.sub(r'[<>:"/\\|?*\x00-\x1f]', " ", t or "").strip(" .")[:70] or "senza nome"
    b, indice = io.BytesIO(), io.StringIO()
    righe = csv.writer(indice, delimiter=";")
    righe.writerow(["Voce", "Data", "Mittente", "Titolo", "Importo", "La mia parte", "Valuta", "Codice", "Genere"])
    sicuro = lambda t: "'" + t if t and t[0] in "=+-@" else t or ""
    with zipfile.ZipFile(b, "w", zipfile.ZIP_STORED) as z:
        for v in [*d_["voci"], {"nome": "Senza voce", "documenti": d_["sciolti"]}]:
            for d in v["documenti"]:
                dati, _ = pl.file(d["paperless_id"], "download")
                z.writestr(f"{pulito(v['nome'])}/{d['data'] or 'senza data'} {pulito(d['mittente'])} {pulito(d['titolo'])} {d['id']}.pdf", dati)
                righe.writerow([v["nome"], d["data"], sicuro(d["mittente"]), sicuro(d["titolo"]), ("da verificare" if dict(d).get("importo_da_verificare") else "") if d["importo_cent"] is None else f"{d['importo_cent'] / 100:.2f}", "" if d["quota_cent"] is None else f"{d['quota_cent'] / 100:.2f}", d["valuta"], d["id"], "" if v["nome"] in SOLO_ENTRATE else {"entrata": "ricevuto", "prova": "prova di pagamento"}.get(genere(d), "")])
        z.writestr("Indice.csv", "\ufeff" + indice.getvalue())
    return b.getvalue()
