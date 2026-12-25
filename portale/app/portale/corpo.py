"""Peso, sonno, attività e temperatura letti da bilance, sensori e orologi. Sono stime degli apparecchi, tenute a parte dagli esami medici.

Ogni collegamento è di una persona sola, si accende e si regola nelle impostazioni; a leggere è il programma sul PC.
Il primo di una fonte si chiama come la fonte («withings»), i successivi «withings-2», «withings-3». Le fonti restano distinte:
per ogni gruppo l'utente sceglie quella che vale per prima, e le altre riempiono solo i giorni in cui lei non ha niente, oppure una sola.
Lo stesso giorno non si somma mai tra due fonti. Un giorno senza misure resta vuoto.
"""
import json
import math
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone

from . import db, persone
from .archivio import Rifiutato

FONTI = {"withings": {"nome": "Withings", "programma": "Collega Withings", "gruppi": ("Peso e corpo", "Sonno", "Temperatura", "Pressione")},
         "google": {"nome": "Google Health", "programma": "Collega Google Health", "gruppi": ("Sonno", "Attività", "Cuore")}}
OGNI = {1: "Ogni ora", 6: "Ogni 6 ore", 24: "Una volta al giorno"}
# tipo: (nome, unità, gruppo, decimali, come). «media» si riassume per settimana o mese; «singola» resta com'è, perché una media nasconderebbe il valore alto.
TIPI = {
    "peso": ("Peso", "kg", "Peso e corpo", 1, "media"),
    "grasso_percento": ("Massa grassa", "%", "Peso e corpo", 1, "media"),
    "muscoli": ("Massa muscolare", "kg", "Peso e corpo", 1, "media"),
    "acqua": ("Acqua corporea", "kg", "Peso e corpo", 1, "media"),
    "ossa": ("Massa ossea", "kg", "Peso e corpo", 1, "media"),
    "grasso_viscerale": ("Grasso viscerale, indice", "", "Peso e corpo", 1, "media"),
    "battito_bilancia": ("Battito sulla bilancia", "battiti/min", "Peso e corpo", 0, "media"),
    "onda_polso": ("Velocità dell'onda di polso", "m/s", "Peso e corpo", 1, "media"),
    "altezza": ("Altezza", "m", "Peso e corpo", 2, "singola"),
    "sonno": ("Ore di sonno", "ore", "Sonno", 1, "media"),
    "sonno_profondo": ("Sonno profondo", "ore", "Sonno", 1, "media"),
    "sonno_rem": ("Sonno REM", "ore", "Sonno", 1, "media"),
    "risvegli": ("Risvegli", "a notte", "Sonno", 0, "media"),
    "battito_sonno": ("Battito medio nel sonno", "battiti/min", "Sonno", 0, "media"),
    "respiro_sonno": ("Respiri nel sonno", "al minuto", "Sonno", 0, "media"),
    "russare": ("Tempo in cui russi", "min", "Sonno", 0, "media"),
    "apnee": ("Pause del respiro, stima del sensore", "all'ora", "Sonno", 0, "media"),
    "passi": ("Passi", "", "Attività", 0, "media"),
    "distanza": ("Distanza", "km", "Attività", 1, "media"),
    "battito_riposo": ("Battito a riposo", "battiti/min", "Cuore", 0, "media"),
    "variabilita_battito": ("Variabilità del battito nel sonno", "ms", "Cuore", 0, "media"),
    "ossigeno": ("Ossigeno nel sonno", "%", "Cuore", 1, "media"),
    "temperatura": ("Temperatura", "°C", "Temperatura", 1, "singola"),
    "pressione_massima": ("Pressione massima", "mmHg", "Pressione", 0, "singola"),
    "pressione_minima": ("Pressione minima", "mmHg", "Pressione", 0, "singola"),
}
GRUPPI = list(dict.fromkeys(t[2] for t in TIPI.values()))
PERNO = {"Sonno": "sonno"}  # una notte è di chi ha misurato quanto si è dormito: durata, fasi e respiro vengono dallo stesso apparecchio
NEL_GRAFICO = ("peso", "grasso_percento", "sonno", "passi", "battito_riposo")  # gli andamenti che si vedono anche accanto agli esami
PRIME = ("peso", "grasso_percento", "sonno", "battito_sonno", "passi", "distanza", "battito_riposo", "variabilita_battito", "temperatura", "pressione_massima", "pressione_minima")  # le altre stanno piegate sotto
PERIODI = {"3": "3 mesi", "12": "Un anno", "tutto": "Tutto"}
VUOTO = {"acceso": False, "persona": "", "gruppi": None, "ogni": 6, "visto": None, "provato": None, "esito": "", "errore": "", "rinnova": False, "scade": None, "chiesto": False}


# ---------- collegamenti ----------
def base(chiave):
    return chiave.partition("-")[0]


def collegamenti(c):
    """{chiave: stato}. Una fonte che nessuno ha collegato c'è lo stesso, senza persona. La persona segue anche un nome cambiato nelle impostazioni."""
    salvati, fam = json.loads(db.leggi_impostazione(c, "corpo_collegamenti", "{}")), persone.elenco(c)
    esito = {}
    for k in sorted({*salvati, *(b for b in FONTI if not any(base(s) == b for s in salvati))}, key=lambda k: (list(FONTI).index(base(k)), len(k), k)):
        f, x = FONTI[base(k)], VUOTO | salvati.get(k, {})
        x["persona"] = persone.chi(x["persona"], fam) if x["persona"] else ""
        x["gruppi"] = list(f["gruppi"]) if x["gruppi"] is None else [g for g in f["gruppi"] if g in x["gruppi"]]
        x["scade_presto"] = bool(x["scade"]) and datetime.fromisoformat(x["scade"]) - datetime.now(timezone.utc) < timedelta(days=1)
        esito[k] = x | {"fonte": base(k), "nome": f["nome"], "programma": f["programma"], "tutti": f["gruppi"]}
    return esito


def _segna(c, chiave, **k):
    s = json.loads(db.leggi_impostazione(c, "corpo_collegamenti", "{}"))
    if chiave not in s:
        raise Rifiutato("Questo collegamento non esiste più: ricarica la pagina")
    s[chiave] |= k
    db.scrivi_impostazione(c, "corpo_collegamenti", json.dumps(s, ensure_ascii=False))


def regola(c, chiave, acceso, persona, gruppi, ogni):
    if base(chiave) not in FONTI:
        raise Rifiutato("Questo collegamento non esiste")
    fonte = FONTI[base(chiave)]
    if any(k != chiave and x["fonte"] == base(chiave) and x["persona"] == persona for k, x in collegamenti(c).items()):
        raise Rifiutato(f"{fonte['nome']} è già collegato per {persona}")
    if persona not in {f["nome"] for f in persone.elenco(c)}:
        raise Rifiutato("Scegli di chi sono le misure")
    if not (gruppi := [g for g in fonte["gruppi"] if g in gruppi]):
        raise Rifiutato("Scegli almeno un tipo di dati, oppure spegni il collegamento")
    if ogni not in OGNI:
        raise Rifiutato("Scegli ogni quanto aggiornare")
    with db.transazione(c):
        _segna(c, chiave, acceso=bool(acceso), persona=persona, gruppi=gruppi, ogni=ogni, chiesto=bool(acceso))
        db.annota(c, db.TU, f"cambiato un collegamento «{fonte['nome']}»: {'acceso' if acceso else 'spento'}")


def collegato(c, fonte, persona):
    """Il programma sul PC ha avuto l'autorizzazione di questa persona. Dà la chiave del suo collegamento: quella che aveva già, o una nuova."""
    if fonte not in FONTI:
        raise Rifiutato("Questo collegamento non esiste")
    if persona not in {f["nome"] for f in persone.elenco(c)}:
        raise Rifiutato("Questa persona non è nell'elenco della famiglia")
    with db.transazione(c):
        s = json.loads(db.leggi_impostazione(c, "corpo_collegamenti", "{}"))
        chiave = next((k for k, x in collegamenti(c).items() if x["fonte"] == fonte and x["persona"] == persona), None) or next(k for k in (fonte, *(f"{fonte}-{n}" for n in range(2, 100))) if k not in s)
        s[chiave] = s.get(chiave, {}) | dict(acceso=True, persona=persona, rinnova=False, scade=None, errore="", chiesto=True)
        db.scrivi_impostazione(c, "corpo_collegamenti", json.dumps(s, ensure_ascii=False))
        db.annota(c, db.TU, f"autorizzato un collegamento «{FONTI[fonte]['nome']}»")
    return chiave


def chiedi(c, fonte):
    _segna(c, fonte, chiesto=True)


def per_il_pc(c):
    """Che cosa deve leggere il programma sul PC."""
    return {k: {n: x[n] for n in ("fonte", "persona", "acceso", "gruppi", "ogni", "chiesto")} | {"letto": bool(x["visto"]), "rinnova": x["rinnova"] or x["scade_presto"]} for k, x in collegamenti(c).items()}


def esito_giro(c, fonte, esito="", errore="", rinnova=False, scade=None):
    """`scade` è l'ora, in secondi, in cui il permesso finisce da solo. Vuoto se dura."""
    ora, scade = db.iso(), scade and datetime.fromtimestamp(int(scade), timezone.utc).isoformat()
    _segna(c, fonte, provato=ora, esito=str(esito)[:200], errore=str(errore)[:200], rinnova=bool(rinnova), scade=scade, chiesto=False, **({} if errore else {"visto": ora}))


def togli(c, chiave):
    """Scollega una persona e cancella le sue misure: restano dal produttore, e ricollegando tornano. Il permesso lo toglie il programma sul PC, al giro dopo."""
    s = json.loads(db.leggi_impostazione(c, "corpo_collegamenti", "{}"))
    if not s.pop(chiave, None):
        raise Rifiutato("Questo collegamento non esiste più: ricarica la pagina")
    with db.transazione(c):
        n = c.execute("DELETE FROM corpo_misura WHERE fonte=?", (chiave,)).rowcount
        db.scrivi_impostazione(c, "corpo_collegamenti", json.dumps(s, ensure_ascii=False))
        db.annota(c, db.TU, f"tolto un collegamento «{FONTI[base(chiave)]['nome']}» con le sue misure")
    return n


# ---------- misure ----------
def ricevi(c, fonte, misure, tutto=False):
    """[[tipo, quando, giorno, valore, dubbia]]. Con `tutto` prendono il posto di quelle che c'erano. Una misura corretta dal produttore prende il posto di quella di prima."""
    x, righe = collegamenti(c).get(fonte), []
    if not x or not x["acceso"]:
        raise Rifiutato("Questo collegamento è spento")
    try:
        for tipo, quando, giorno, valore, dubbia in misure:
            if tipo not in TIPI or TIPI[tipo][2] not in x["gruppi"]:
                continue
            valore = float(valore)
            if not math.isfinite(valore) or valore < 0:
                raise ValueError
            righe.append((fonte, tipo, int(quando), date.fromisoformat(giorno).isoformat(), valore, int(bool(dubbia))))
    except (TypeError, ValueError):
        raise Rifiutato("Le misure non sono valide") from None
    with db.transazione(c):
        if tutto and righe:  # una risposta vuota non cancella la storia
            c.execute("DELETE FROM corpo_misura WHERE fonte=?", (fonte,))
        c.executemany("""INSERT INTO corpo_misura(fonte,tipo,quando,giorno,valore,dubbia) VALUES(?,?,?,?,?,?)
                         ON CONFLICT(fonte,tipo,quando) DO UPDATE SET giorno=excluded.giorno, valore=excluded.valore, dubbia=excluded.dubbia""", righe)
    return len(righe)


def scegli_fonte(c, persona, gruppo, fonte):
    """«google»: solo quella. «google+»: prima quella, e le altre riempiono i giorni vuoti."""
    if gruppo not in GRUPPI or fonte.removesuffix("+") not in FONTI:
        raise Rifiutato("Questa scelta non esiste")
    db.scrivi_impostazione(c, f"corpo_fonte:{persona}:{gruppo}", fonte)


def misure(c, persona):
    """{tipo: {fonte: [(giorno, valore)]}} per una persona, senza quelle che l'apparecchio non sa a chi attribuire."""
    esito = defaultdict(lambda: defaultdict(list))
    for f, x in collegamenti(c).items():
        if x["persona"] == persona:
            for r in c.execute("SELECT tipo, giorno, valore FROM corpo_misura WHERE fonte=? AND NOT dubbia ORDER BY quando", (f,)):
                if TIPI[r["tipo"]][2] in x["gruppi"]:
                    esito[r["tipo"]][x["fonte"]].append((r["giorno"], r["valore"]))
    return esito


def ci_sono(c):
    """I nomi di chi ha almeno una misura."""
    piene = {r[0] for r in c.execute("SELECT DISTINCT fonte FROM corpo_misura")}
    return {x["persona"] for k, x in collegamenti(c).items() if k in piene}


def _ordine(c, persona, gruppo, tutte):
    """(le fonti che hanno questo gruppo, quelle che valgono in ordine). Si decide a ogni lettura: una notte arrivata dopo prende da sola il suo posto."""
    ci = [k for k in FONTI if any(k in x for t, x in tutte.items() if TIPI[t][2] == gruppo)]
    scelta = db.leggi_impostazione(c, f"corpo_fonte:{persona}:{gruppo}") or ""
    if scelta in ci:
        return ci, [scelta]
    prima = scelta.removesuffix("+")
    return ci, sorted(ci, key=lambda k: k != prima)


def _unite(tutte, gruppo, ordine):
    """{tipo: [(giorno, valore, fonte)]}: ogni giorno è di una fonte sola, la prima che lo ha."""
    suoi = {t: x for t, x in tutte.items() if TIPI[t][2] == gruppo}
    if len(ordine) == 1:
        return {t: [(g, v, f) for g, v in x[f]] for t, x in suoi.items() for f in [ordine[0] if ordine[0] in x else next(iter(x))]}
    di_chi = {}
    for tipi in ([PERNO[gruppo]] if gruppo in PERNO else [], suoi):
        for f in ordine:
            for t in tipi:
                for g, _ in suoi.get(t, {}).get(f, ()):
                    di_chi.setdefault(g, f)
    return {t: p for t, x in suoi.items() if (p := sorted(((g, v, f) for f in x for g, v in x[f] if di_chi[g] == f), key=lambda m: m[0]))}


def _nomi(punti, passo):
    """{settimana o mese: chi l'ha misurato}."""
    chi = defaultdict(set)
    for g, _, f in punti:
        chi[_passo(date.fromisoformat(g), passo)].add(f)
    return {g: " e ".join(FONTI[k]["nome"] for k in FONTI if k in ff) for g, ff in chi.items()}


def _passo(giorno, passo):
    """Il giorno che rappresenta la settimana o il mese."""
    if passo == "mese":
        return giorno.replace(day=15)
    return giorno - timedelta(giorno.weekday()) + timedelta(3) if passo == "settimana" else giorno


def medie(punti, passo):
    """[(giorno, media, quanti giorni)]. Prima la media di ogni giorno, così chi si pesa tre volte non conta il triplo."""
    giorni, gruppi = defaultdict(list), defaultdict(list)
    for g, v in punti:
        giorni[g].append(v)
    for g, v in giorni.items():
        gruppi[_passo(date.fromisoformat(g), passo)].append(sum(v) / len(v))
    return [(g, sum(v) / len(v), len(v)) for g, v in sorted(gruppi.items())]


def scrivi(v, tipo):
    return f"{v:,.{TIPI[tipo][3]}f}".replace(",", "’")


def vista(c, persona, periodo="", oggi=None):
    """Quello che mostra la sezione, un gruppo alla volta."""
    oggi, tutte = oggi or date.today(), misure(c, persona)
    ultimi = [f[-1][0] for x in tutte.values() for f in x.values()]
    if periodo not in PERIODI:
        periodo = "12" if any(g >= (oggi - timedelta(365)).isoformat() for g in ultimi) or not ultimi else "tutto"
    primo = date.fromisoformat(min((f[0][0] for x in tutte.values() for f in x.values()), default=oggi.isoformat()))
    da = primo if periodo == "tutto" else oggi - timedelta(91 if periodo == "3" else 365)
    passo = "giorno" if (oggi - da).days < 100 else "settimana" if (oggi - da).days < 800 else "mese"
    gruppi = []
    for gruppo in GRUPPI:
        fonti, ordine = _ordine(c, persona, gruppo, tutte)
        if not fonti:
            continue
        unite, voci, giorni = _unite(tutte, gruppo, ordine), [], defaultdict(set)
        for tipo, (nome, unita, g, _, come) in TIPI.items():
            if g != gruppo or tipo not in unite:
                continue
            punti = unite[tipo]
            dentro = [m for m in punti if da.isoformat() <= m[0] <= oggi.isoformat()]
            for x, _, f in dentro:
                giorni[f].add(x)
            serie = medie([m[:2] for m in dentro], passo) if come == "media" else [(date.fromisoformat(x), v, 1) for x, v, _ in dentro]
            chi = _nomi(dentro, passo if come == "media" else "giorno")
            stessa = len({f for *_, f in dentro}) == 1  # tra due apparecchi la differenza non dice come è cambiata la persona
            voci.append(dict(tipo=tipo, nome=nome, unita=unita, come=come, fonte=FONTI[punti[-1][2]]["nome"], chi=chi if len(fonti) > 1 else {}, giorno=punti[-1][0], ultimo=scrivi(punti[-1][1], tipo), serie=serie,
                             cambio=scrivi(abs(d), tipo) if (d := serie[-1][1] - serie[0][1] if come == "media" and stessa and len(serie) > 2 else 0) and round(abs(d), TIPI[tipo][3]) else "", su=d > 0))
        gruppi.append(dict(nome=gruppo, voci=voci, fonte=ordine[0] if len(ordine) == 1 and len(fonti) > 1 else f"{ordine[0]}+",
                           scelte=[(f"{f}+", f"{FONTI[f]['nome']}, poi {' e '.join(FONTI[k]['nome'] for k in fonti if k != f)}") for f in fonti] + [(f, f"Solo {FONTI[f]['nome']}") for f in fonti] if len(fonti) > 1 else [],
                           giorni=[(FONTI[f]["nome"], len(giorni[f])) for f in ordine if giorni[f]] if len(ordine) > 1 else []))
    dubbie = sum(n for f, n in c.execute("SELECT fonte, count(DISTINCT quando) FROM corpo_misura WHERE dubbia GROUP BY fonte").fetchall() if collegamenti(c).get(f, VUOTO)["persona"] == persona)
    return dict(gruppi=gruppi, periodo=periodo, periodi=PERIODI, da=da, a=oggi, passo=passo, dubbie=dubbie)


def nel_tempo(c, persona):
    """Le medie mensili da mettere sotto gli esami, nella forma del loro grafico: [(tipo, [punti])]."""
    tutte, esito = misure(c, persona), []
    for tipo in NEL_GRAFICO:
        if tipo in tutte:
            nome, unita, gruppo, _, _ = TIPI[tipo]
            punti = _unite(tutte, gruppo, _ordine(c, persona, gruppo, tutte)[1]).get(tipo, [])
            chi = _nomi(punti, "mese")
            esito.append((tipo, [dict(data=g.isoformat(), valore=v, limiti={"minimo": None, "massimo": None}, origine="nessuna", segno="medio",
                                      nota=f"{nome}: {scrivi(v, tipo)} {unita}, media di {g:%m.%Y} su {n} {'giorno' if n == 1 else 'giorni'}. {chi[g]}, stima dell'apparecchio") for g, v, n in medie([m[:2] for m in punti], "mese")]))
    return esito


def da_rinnovare(c):
    """I collegamenti accesi che non leggono più finché l'utente non li autorizza di nuovo, o che lo faranno entro un giorno."""
    return [k for k, x in collegamenti(c).items() if x["acceso"] and (x["rinnova"] or x["scade_presto"])]
