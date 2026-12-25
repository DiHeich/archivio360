"""Di chi è ogni cosa. Lo stesso nome arriva scritto in molti modi: qui diventa uno solo.

Un documento può riguardare più persone. Nelle liste compare per ognuna; nei conti no, altrimenti la stessa spesa si sommerebbe due volte:
le spese di più persone, o di nessuna in particolare, stanno in «In comune».
Gli animali hanno un gruppo loro. I documenti di chi non è in famiglia restano consultabili, ma fuori dai conti della famiglia.
"""
import json
import re
import unicodedata

from . import db
from .archivio import Rifiutato

COMUNE, ALTRI, ANIMALI = "comune", "altri", "animali"
BESTIA = "\u00a7"  # davanti al nome di un animale: non si confonde con una persona che si chiama uguale
FUORI = "Altre persone"  # area dei documenti di chi non è in famiglia
INSIEME = re.compile(r"\s+(?:e|ed|und|et|and)\s+|\s*[,;/&+]\s*", re.I)
GENERICHE = {"famiglia", "fam", "familie", "famille", "signori", "coniugi", "e", "ed"}


def _parole(nome):
    piatto = "".join(x for x in unicodedata.normalize("NFD", nome or "") if not unicodedata.combining(x))
    return set(re.findall(r"[^\W\d_]+", piatto.casefold()))


def famiglia(c):
    """[{nome, breve, figlio, archiviato, noti}], come l'ha scritta l'utente. Chi è archiviato c'è ancora: i suoi documenti restano nei conti."""
    return json.loads(db.leggi_impostazione(c, "famiglia", "[]"))


def attivi(elenco_):
    """Quelli da proporre nelle scelte: chi è archiviato non compare più."""
    return [x for x in elenco_ if not x.get("archiviato")]


def elenco(c):
    """La famiglia, oppure i nomi trovati nei documenti finché il proprietario non l'ha indicata."""
    if fam := famiglia(c):
        return fam
    nomi = {p for r in c.execute("SELECT DISTINCT persone FROM documento") for p in json.loads(r[0])} | {r[0] for r in c.execute("SELECT DISTINCT persona FROM fisso WHERE persona<>''")}
    return [{"nome": n, "breve": n, "figlio": False} for n in sorted(nomi)]


def chi(nome, fam):
    """'Prova Mario' e 'Signor Mario Prova' diventano 'Mario Prova'. Un nome che va bene per più persone resta com'è."""
    p, nome = _parole(nome), " ".join((nome or "").split())
    esatti = [f["nome"] for f in fam if p and p in (_parole(f["nome"]), *map(_parole, f.get("noti", [])))]  # «noti» sono i nomi che aveva prima
    trovati = esatti or [f["nome"] for f in fam if p and (p <= _parole(f["nome"]) or _parole(f["nome"]) <= p)]
    return trovati[0] if len(trovati) == 1 else nome


def norma(nomi, fam):
    """Nomi uniformi, senza ripetizioni. 'Mario e Lina Prova' sono due persone, se tutte e due sono in famiglia."""
    noti, esito = {f["nome"] for f in fam}, []
    for n in nomi or []:
        parti = [chi(x, fam) for x in INSIEME.split(str(n)) if x.strip()]
        for x in parti if len(parti) > 1 and set(parti) <= noti else [chi(str(n), fam)]:
            if x and x not in esito:
                esito.append(x)
    return esito


def di(d):
    """Di chi è un documento, animali compresi."""
    if (suoi := json.loads(d["animali"])) or d["area"] == "Animali" or d["categoria"] == "Animali":
        return [BESTIA + a for a in suoi] or [BESTIA]
    return json.loads(d["persone"]) or (["Altra persona"] if d["area"] == FUORI and not d["persone_mano"] else [])


def di_fisso(r):
    return [BESTIA + r["persona"]] if r["tipo"] == "Animali" else [r["persona"]] if r["persona"] else []


def animali(c):
    """[{nome, specie, razza, sesso, archiviato, noti}]. Il programma del PC li riporta nel file delle scansioni."""
    return [a for a in tutti_gli_animali(c) if not a.get("eliminato")]


def tutti_gli_animali(c):
    """Anche quelli eliminati: il file delle scansioni può averli ancora, e non devono tornare."""
    return json.loads(db.leggi_impostazione(c, "animali", "[]"))


def ricevi_animali(c, dati):
    """Dal file delle scansioni arrivano solo gli animali che il portale non conosce ancora."""
    try:
        puliti = [{k: " ".join(str(a.get(k) or "").split())[:40] for k in ("nome", "specie", "razza", "sesso")} for a in dati["animali"][:30]]
    except (KeyError, TypeError, AttributeError):
        raise Rifiutato("L'elenco degli animali non è valido") from None
    if not all(a["nome"] for a in puliti):
        raise Rifiutato("L'elenco degli animali non è valido")
    ci_sono = tutti_gli_animali(c)
    visti = {n.casefold() for a in ci_sono for n in (a["nome"], *a.get("noti", []))}
    if nuovi := [a for a in puliti if a["nome"].casefold() not in visti]:
        db.scrivi_impostazione(c, "animali", json.dumps(ci_sono + nuovi, ensure_ascii=False))


def nomi_animali(c, nomi):
    """I nomi scritti in una scheda, aggiornati se nel frattempo un animale ha cambiato nome."""
    ora = {n: a["nome"] for a in animali(c) for n in a.get("noti", [])}
    return list(dict.fromkeys(ora.get(n, n) for n in (str(x)[:40] for x in nomi or [])))


def quale_animale(c, nome):
    return next((a["nome"] for a in animali(c) if a["nome"].casefold() == (nome or "").strip().casefold()), "")


def di_animale(nomi, nome):
    """Per i conti: la spesa è solo di quell'animale. Con nome vuoto: quelle di più animali, o senza nome."""
    return nomi == [BESTIA + nome] if nome else nomi == [BESTIA] or (len(nomi) > 1 and nomi[0].startswith(BESTIA))


def nostro(c):
    """Falso per i documenti di chi non è in famiglia, che non entrano nei conti e nelle imposte. Una scelta dell'utente vale più della cartella."""
    fam = famiglia(c)
    return lambda d: (d["persone_mano"] or d["area"] != FUORI) and (not fam or gruppo(di(d), fam) != ALTRI)


def _generico(nome, fam):
    """«Famiglia Prova» o solo «Prova»: vale per più persone di casa."""
    return sum((_parole(nome) - GENERICHE) <= _parole(f["nome"]) for f in fam) > 1


def gruppo(nomi, fam):
    """Una sola risposta per documento: il nome breve, «comune» o «altri»."""
    if any(n.startswith(BESTIA) for n in nomi):
        return ANIMALI
    suoi = [f["breve"] for f in fam if f["nome"] in nomi]
    if len(suoi) == 1:
        return suoi[0]
    return COMUNE if suoi or all(_generico(n, fam) for n in nomi) else ALTRI


def riguarda(nomi, quale, fam):
    """Per le liste: compare per ogni persona nominata, anche di fuori."""
    return not quale or quale in nomi or any(f["breve"] == quale and f["nome"] in nomi for f in fam) or gruppo(nomi, fam) == quale


def solo(nomi, quale, fam):
    """Per i conti: ogni importo sta in un gruppo solo. Con il nome di una persona di fuori, le spese che sono solo di chi è fuori."""
    g = gruppo(nomi, fam)
    return not quale or g == quale or (g == ALTRI and quale in nomi)


def scelta(valore, fam, fuori=()):
    """La persona chiesta in una pagina, per nome breve o intero. Vuoto se non esiste. «fuori» sono i nomi di chi non è in famiglia."""
    if valore in fuori:
        return valore
    v = " ".join((valore or "").split())
    if v.casefold() in (COMUNE, ALTRI, ANIMALI):
        return v.casefold()
    return next((f["breve"] for f in fam if v and v.casefold() in (f["breve"].casefold(), f["nome"].casefold())), "") or next((f["breve"] for f in fam if v and f["nome"] == chi(v, fam)), "")


def brevi(nomi, fam):
    corti = {f["nome"]: f["breve"] for f in fam}
    return ", ".join("Animali" if n == BESTIA else corti.get(n, n.removeprefix(BESTIA)) for n in nomi)


def schede(c, fam):
    """Le scelte da mostrare in cima alle pagine. Con una persona sola non servono."""
    if len(fam) < 2:
        return []
    usati = {gruppo(di(r), fam) for r in c.execute("SELECT DISTINCT persone, persone_mano, animali, area, categoria FROM documento WHERE stato<>'cestino'")}
    return [("", "Tutti"), *((f["breve"], f["breve"]) for f in fam if not f.get("archiviato") or f["breve"] in usati), (COMUNE, "In comune"), *([(ANIMALI, "Animali")] if ANIMALI in usati or attivi(animali(c)) else []), *([(ALTRI, "Altre persone")] if ALTRI in usati else [])]


def imposta(c, righe):
    """Salva la famiglia e riscrive i nomi già presenti. Ogni riga può portare `prima`, il nome che aveva."""
    fam, cambiati, prima_ = [], {}, {f["nome"]: f for f in famiglia(c)}
    for r in righe:
        nome = " ".join((r.get("nome") or "").split())[:80]
        if not nome:
            continue
        breve = " ".join((r.get("breve") or "").split())[:30] or nome.split()[0]
        if breve.casefold() in (COMUNE, ALTRI, ANIMALI) or any(breve.casefold() == f["breve"].casefold() or _parole(nome) == _parole(f["nome"]) for f in fam):
            raise Rifiutato(f"«{breve}» c'è già, anche tra gli archiviati: scegli un nome breve diverso")
        era = prima_.get(r.get("prima"), {})
        fam.append({"nome": nome, "breve": breve, "figlio": bool(r.get("figlio")), "archiviato": bool(r.get("archiviato")),
                    "nascita": r.get("nascita") or "", "sesso": r.get("sesso") or "",  # servono solo alle soglie indicative degli esami
                    "noti": [n for n in dict.fromkeys([*era.get("noti", []), *([era["nome"]] if era else [])]) if n != nome]})
        if r.get("prima"):
            cambiati[r["prima"]] = nome
    nuovo = lambda n: cambiati.get(n, n)
    with db.transazione(c):
        db.scrivi_impostazione(c, "famiglia", json.dumps(fam, ensure_ascii=False))
        for r in c.execute("SELECT id, persone, animali, divisa FROM documento").fetchall():
            v = json.dumps(norma([nuovo(n) for n in json.loads(r["persone"])], fam), ensure_ascii=False)
            if v != r["persone"]:
                c.execute("UPDATE documento SET persone=? WHERE id=?", (v, r["id"]))
            if r["divisa"] and not _divisa(json.loads(v), json.loads(r["animali"]), fam):  # chi era di fuori adesso è in famiglia
                c.execute("UPDATE documento SET divisa=0 WHERE id=?", (r["id"],))
        for tabella in ("fisso", "conto"):
            for r in c.execute(f"SELECT id, persona FROM {tabella} WHERE persona<>''" + (" AND tipo<>'Animali'" if tabella == "fisso" else "")).fetchall():
                c.execute(f"UPDATE {tabella} SET persona=? WHERE id=?", (chi(nuovo(r["persona"]), fam), r["id"]))
    return fam


def _righe(fam):
    return [f | {"prima": f["nome"]} for f in fam]


def salva_persona(c, prima, nome, breve, figlio, nascita="", sesso=""):
    """Aggiunge una persona, oppure cambia quella che si chiamava «prima»."""
    nome, fam = " ".join((nome or "").split()), _righe(famiglia(c))
    if not nome:
        raise Rifiutato("Scrivi il nome completo")
    if prima and prima not in {f["nome"] for f in fam}:
        raise Rifiutato("Questa persona non c'è più: ricarica la pagina")
    if nascita and not re.fullmatch(r"(19|20)\d\d-\d\d-\d\d", nascita.strip()):
        raise Rifiutato("La data di nascita non è valida")
    nuova = {"nome": nome, "breve": breve, "figlio": figlio, "nascita": nascita.strip(), "sesso": sesso if sesso in ("m", "f") else ""}
    imposta(c, [f | nuova if f["nome"] == prima else f for f in fam] + ([] if prima else [nuova]))


def _riscrivi_animali(c, tutti, vecchio=None, nuovo=None):
    tutti = _senza_nomi_in_uso(tutti)
    with db.transazione(c):
        db.scrivi_impostazione(c, "animali", json.dumps(tutti, ensure_ascii=False))
        if vecchio and vecchio != nuovo:
            for r in c.execute("SELECT id, animali FROM documento WHERE animali<>'[]'").fetchall():
                if vecchio in (nomi := json.loads(r["animali"])):
                    c.execute("UPDATE documento SET animali=? WHERE id=?", (json.dumps([nuovo if n == vecchio else n for n in nomi], ensure_ascii=False), r["id"]))
            c.execute("UPDATE fisso SET persona=? WHERE tipo='Animali' AND persona=?", (nuovo, vecchio))


def _senza_nomi_in_uso(tutti):
    """Un nome dato a qualcun altro non è più il vecchio nome di chi lo portava."""
    usati = {x["nome"].casefold() for x in tutti}
    return [x | {"noti": [n for n in x["noti"] if n.casefold() not in usati]} if x.get("noti") else x for x in tutti]


def salva_animale(c, prima, nome, specie, razza, sesso):
    pulito = lambda v: " ".join((v or "").split())[:40]
    dati, tutti = {"nome": pulito(nome), "specie": pulito(specie), "razza": pulito(razza), "sesso": pulito(sesso)}, tutti_gli_animali(c)
    if not dati["nome"]:
        raise Rifiutato("Scrivi il nome dell'animale")
    era = next((a for a in tutti if a["nome"] == prima), None)
    if prima and not era:
        raise Rifiutato("Questo animale non c'è più: ricarica la pagina")
    uguale = next((a for a in tutti if a is not era and a["nome"].casefold() == dati["nome"].casefold()), None)
    if uguale and not uguale.get("eliminato"):
        raise Rifiutato(f"«{dati['nome']}» c'è già, anche tra gli archiviati")
    tutti = [a for a in tutti if a is not uguale]
    if not era:
        return _riscrivi_animali(c, [*tutti, dati])
    dati |= {"archiviato": bool(era.get("archiviato")), "noti": [n for n in dict.fromkeys([*era.get("noti", []), era["nome"]]) if n != dati["nome"]]}
    _riscrivi_animali(c, [dati if a is era else a for a in tutti], era["nome"], dati["nome"])


def quanti(c, genere, nome):
    """Quanti documenti, spese fisse e conti nominano una persona o un animale."""
    colonna, segno = ("animali", "=") if genere == "animali" else ("persone", "<>")
    documenti = c.execute(f"SELECT count(*) FROM documento WHERE EXISTS(SELECT 1 FROM json_each({colonna}) WHERE value=?1)" + ("" if genere == "animali" else " OR paga_nome=?1"), (nome,)).fetchone()[0]
    altro = c.execute(f"SELECT count(*) FROM fisso WHERE tipo{segno}'Animali' AND persona=?", (nome,)).fetchone()[0]
    return documenti, altro + (c.execute("SELECT count(*) FROM conto WHERE persona=?", (nome,)).fetchone()[0] if genere != "animali" else 0)


def archivia(c, genere, nome, si=True):
    """Chi è archiviato non si propone più e il programma delle scansioni non lo cerca. Documenti, spese e nomi restano come sono."""
    tutti = {"persone": famiglia, "esterni": esterni, "animali": animali}[genere](c)
    if nome not in {x["nome"] for x in tutti}:
        raise Rifiutato("Non c'è più: ricarica la pagina")
    if genere == "persone":
        if si and [x["nome"] for x in attivi(tutti)] == [nome]:
            raise Rifiutato("Deve restare almeno una persona")
        return imposta(c, [f | {"archiviato": si if f["nome"] == nome else f.get("archiviato")} for f in _righe(tutti)])
    if genere == "esterni":
        return _scrivi_esterno(c, next(x for x in tutti if x["nome"] == nome) | {"archiviato": si}, nome)
    _riscrivi_animali(c, [a | {"archiviato": si} if a["nome"] == nome else a for a in tutti_gli_animali(c)])


def elimina(c, genere, nome):
    """Solo per chi è archiviato e non compare da nessuna parte, per esempio un nome scritto per sbaglio."""
    x = next((x for x in {"persone": famiglia, "esterni": esterni, "animali": animali}[genere](c) if x["nome"] == nome and x.get("archiviato")), None)
    if not x or any(quanti(c, genere, nome)):
        raise Rifiutato("Si può eliminare solo chi è archiviato e non ha documenti o spese")
    if genere == "persone":
        return imposta(c, [f for f in _righe(famiglia(c)) if f["nome"] != nome])
    if genere == "esterni":
        return _scrivi_esterno(c, None, nome)
    _riscrivi_animali(c, [a | {"eliminato": True} if a["nome"] == nome else a for a in tutti_gli_animali(c)])


def esterni(c):
    """Chi non è in famiglia: i nomi aggiunti dall'utente e quelli che compaiono nei documenti. [{nome, archiviato, noti}]"""
    if not (fam := famiglia(c)):
        return []
    casa = {f["nome"] for f in fam}
    scritti = {e["nome"]: e for e in json.loads(db.leggi_impostazione(c, "esterni", "[]")) if chi(e["nome"], fam) not in casa}
    nomi = {n for r in c.execute("SELECT DISTINCT persone, paga_nome FROM documento WHERE stato<>'cestino'") for n in [*json.loads(r["persone"]), r["paga_nome"]]}
    trovati = {n: {"nome": n, "archiviato": False, "noti": []} for n in nomi if n and n not in casa and not _generico(n, fam)}
    return sorted((trovati | scritti).values(), key=lambda e: e["nome"].casefold())


def nomi_esterni(c, nomi):
    """I nomi di una scheda: chi è fuori dalla famiglia prende il nome che ha adesso nel portale."""
    casa = {f["nome"] for f in famiglia(c)}
    if all(n in casa for n in nomi):
        return nomi
    fuori = esterni(c)
    ora = lambda n: n if n in casa else next((e["nome"] for e in fuori if _parole(n) and _parole(n) in map(_parole, (e["nome"], *e["noti"]))), n)
    return list(dict.fromkeys(map(ora, nomi)))


def quale_esterno(c, nome):
    """Un nome scritto a mano. Se è già conosciuto, in famiglia o fuori, vale quello: «Anna» diventa «Anna Esterna», se ce n'è una sola."""
    nome = " ".join((nome or "").split())[:80]
    if nome and not _parole(nome):
        raise Rifiutato("Scrivi il nome della persona")
    if not nome or (di_casa := chi(nome, fam := famiglia(c))) in {f["nome"] for f in fam}:
        return nome and di_casa
    fuori = esterni(c)
    return n if (n := nomi_esterni(c, [nome])[0]) in {e["nome"] for e in fuori} else chi(nome, fuori)


def _scrivi_esterno(c, dati, prima=""):
    altri = [e for e in json.loads(db.leggi_impostazione(c, "esterni", "[]")) if e["nome"] != prima]
    db.scrivi_impostazione(c, "esterni", json.dumps(altri + ([dati] if dati else []), ensure_ascii=False))


def salva_esterno(c, prima, nome):
    """Aggiunge una persona di fuori, oppure cambia nome a quella che si chiamava «prima», in tutti i documenti."""
    nome, fam, fuori = " ".join((nome or "").split())[:80], famiglia(c), esterni(c)
    if not _parole(nome):
        raise Rifiutato("Scrivi il nome completo")
    if not fam:
        raise Rifiutato("Indica prima chi c'è in famiglia")
    era = next((e for e in fuori if e["nome"] == prima), None)
    if prima and not era:
        raise Rifiutato("Questa persona non c'è più: ricarica la pagina")
    if chi(nome, fam) in {f["nome"] for f in fam}:
        raise Rifiutato(f"«{nome}» è già in famiglia")
    if any(e is not era and _parole(nome) == _parole(e["nome"]) for e in fuori):
        raise Rifiutato(f"«{nome}» c'è già, anche tra gli archiviati")
    era = era or {"noti": []}
    noti = [n for n in dict.fromkeys([*era["noti"], *([prima] if prima else [])]) if n != nome]
    with db.transazione(c):
        _scrivi_esterno(c, {"nome": nome, "archiviato": bool(era.get("archiviato")), "noti": noti}, prima)
        if prima and prima != nome:
            for r in c.execute("SELECT id, persone FROM documento WHERE persone<>'[]'").fetchall():
                if prima in (nomi := json.loads(r["persone"])):
                    c.execute("UPDATE documento SET persone=? WHERE id=?", (json.dumps([nome if n == prima else n for n in nomi], ensure_ascii=False), r["id"]))
            c.execute("UPDATE documento SET paga_nome=? WHERE paga_nome=?", (nome, prima))
            c.execute("UPDATE fisso SET persona=? WHERE persona=? AND tipo<>'Animali'", (nome, prima))
            c.execute("UPDATE conto SET persona=? WHERE persona=?", (nome, prima))


def _divisa(nomi, bestie, fam):
    """Vero se una cosa è insieme di qualcuno di casa e di qualcuno di fuori."""
    di_casa = [n in {f["nome"] for f in fam} or _generico(n, fam) for n in nomi]
    return not all(di_casa) and (any(di_casa) or bool(bestie))


def correggi(c, id_, nomi, bestie=(), nuovo=""):
    """Scelta dell'utente: il modello non la cambia più. La cartella e la protezione del documento restano come sono.
    Se è diviso con chi non è in famiglia, conta solo la propria parte, e finché manca non conta."""
    fam, d = famiglia(c), c.execute("SELECT * FROM documento WHERE id=?", (id_,)).fetchone()
    if not d:
        raise Rifiutato("Questo documento non esiste")
    puliti = nomi_esterni(c, norma([str(n)[:80] for n in nomi[:12]], fam))
    if (altro := quale_esterno(c, nuovo)) and altro not in puliti:
        puliti.append(altro)
    noti = [n for n in (a["nome"] for a in animali(c)) if n in bestie]
    prima, nostro_ = d["fiscale_mano"], nostro(c)
    era_nostro = nostro_(d)
    c.execute("UPDATE documento SET persone=?, animali=?, persone_mano=1, divisa=? WHERE id=?",
              (json.dumps(puliti, ensure_ascii=False), json.dumps(noti, ensure_ascii=False), int(bool(fam) and _divisa(puliti, noti, fam)), id_))
    ora = c.execute("SELECT * FROM documento WHERE id=?", (id_,)).fetchone()
    # La scelta fatta per le imposte si mette da parte finché il documento è solo di chi non è in famiglia, e poi torna.
    adesso = 1 if nostro_(ora) and prima else 2 if era_nostro and prima else prima
    c.execute("UPDATE documento SET fiscale_mano=? WHERE id=?", (adesso, id_))
    return ora
