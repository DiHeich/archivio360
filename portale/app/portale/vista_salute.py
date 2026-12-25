"""La cartella di una persona. Le letture in attesa restano distinte dai valori confermati."""
import json
import re
from collections import Counter, defaultdict
from urllib.parse import urlencode

from . import clinica, corpo, grafici, impostazioni, persone, quadro, salute, soglie

SEZIONI = {"riepilogo": "Riepilogo", "valori": "Valori", "immagini": "Esami per immagini",
           "corpo": "Peso, sonno e attività", "cure": "Cure e diagnosi", "documenti": "Documenti", "confermare": "Da confermare"}
AMBITI = {
    "Urina": "urina",
    "Pressione e corpo": "pressione frequenza saturazione temperatura peso altezza bmi circonferenza",
    "Vista": "occhio",
    "Sangue": "emoglobina eritrociti leucociti trombociti piastrine ematocrito mcv mch mchc rdw neutrofili linfociti monociti eosinofili basofili reticolociti ferritina ferro transferrina sanguigno rhesus",
    "Infiammazione": "crp pcr ves",
    "Fegato": "alt ast ggt got gpt sgot sgpt alat asat bilirubina fosfatasi gamma",
    "Reni": "creatinina urea azotemia egfr gfr uricemia urico albuminuria",
    "Grassi": "colesterolo hdl ldl trigliceridi apolipoproteina",
    "Zuccheri": "glucosio glicemia hba1c insulina",
    "Vitamine e minerali": "vitamina folati folico zinco rame calcio potassio sodio cloro magnesio fosforo",
    "Tiroide": "tsh ft3 ft4 tiroxina tireoperossidasi tireoglobulina",
    "Infezioni e vaccini": "epatite hiv covid parotite tetano morbillo rosolia varicella",
    "Altri": "",
}
ORDINE = [k for k in AMBITI if k not in (prima := ("Urina", "Pressione e corpo", "Vista", "Altri"))] + list(prima)  # sulla pagina il sangue viene prima


def ambito(nome):
    parole = set(re.findall(r"\w+", nome.casefold()))
    return next((a for a, termini in AMBITI.items() if parole.intersection(termini.split())), "Altri")


def anno(d):
    return (d["data"] or "")[:4] or "Senza data"


def per_anno(voci, documento):
    anni = defaultdict(list)
    for v in voci:
        anni[anno(documento(v))].append(v)
    return dict(anni)


def cronologia(docs, via):
    conteggi = Counter((anno(d), d["categoria"] or "Altro") for d in docs if d["data"])
    if not conteggi:
        return ""
    estremi = [int(a) for a, _ in conteggi]
    anni = [str(a) for a in range(min(estremi), max(estremi) + 1)] if max(estremi) - min(estremi) < 60 else sorted(set(a for a, _ in conteggi))
    tipi = Counter(d["categoria"] or "Altro" for d in docs if d["data"]).most_common()
    gruppi = {k: [k] for k, _ in tipi[:4]}
    if len(tipi) > 4:
        gruppi["Altri documenti"] = [k for k, _ in tipi[4:]]
    serie = [(nome, f"tipo{i}", [sum(conteggi[a, k] for k in categorie) for a in anni])
             for i, (nome, categorie) in enumerate(gruppi.items())]
    return grafici.pile(anni, serie, "", "Documenti per anno", lambda a: via("documenti", anno=a) + "#anno-" + a,
                        ogni=max(1, (len(anni) + 5) // 6))


# Ogni risultato sta in un gruppo solo: chi aspetta conferma non è ancora né dentro né fuori.
STATI = {"ok": "Nell’intervallo", "fuori": "Fuori intervallo", "entro": "Entro la soglia indicativa", "oltre": "Oltre la soglia indicativa",
         "senza": "Senza intervallo", "parole": "A parole", "attesa": "Da confermare"}
CONTROLLI = {"claude": "Verificati da Claude", "mano": "Confermati a mano", "dubbio": "Con un dubbio di lettura"}


def eta(nascita, data):
    if not nascita or not data:
        return None
    return int(data[:4]) - int(nascita[:4]) - (data[5:] < nascita[5:])


def prepara(r, titolo, sesso=None, nascita=None):
    """I limiti indicativi restano nella vista, mai nella riga registrata."""
    r = salute.leggibile(r)
    parola = isinstance(r["valore"], str)
    limiti = {k: r[k] for k in ("minimo", "massimo")}
    origine = "nessuna"
    if any(v is not None for v in limiti.values()):
        origine = "laboratorio"
    elif not parola and r["unita"] and (s := soglie.trova(r["nome"], r["unita"], sesso, eta(nascita, r["data"]))):
        if s["minimo"] is not None or s["massimo"] is not None:
            origine, limiti = "indicativa", s
    a, b, x = limiti["minimo"], limiti["massimo"], r["valore"]
    lontano = 0 if parola else x - b if b is not None and x > b else a - x if a is not None and x < a else 0
    stato = "parole" if parola else "attesa" if r["stato"] != "confermato" else "senza" if origine == "nessuna" else \
        ("fuori" if lontano else "ok") if origine == "laboratorio" else "oltre" if lontano else "entro"
    dubbi = r.get("dubbi") or []
    controllo = "dubbio" if dubbi else "claude" if r.get("verificato") == "Claude" else "mano" if stato not in ("attesa", "parole") else ""
    lim = ", ".join(f"{k} {limiti[k]:.10g}" for k in ("minimo", "massimo") if limiti[k] is not None)
    if origine == "indicativa":
        lim = f"Senza intervallo del laboratorio, soglia indicativa ({limiti['fonte']}), {lim}"
    elif origine == "laboratorio":
        lim = "Laboratorio, " + lim
    else:
        lim = "Senza intervallo"
    protezione = r["protezione"] is not None
    if protezione:
        lim += f", minimo {r['protezione']:.10g} per la protezione del vaccino, non è un limite di malattia"
    valore = x if parola else f"{x:.10g}"
    data = ".".join(reversed(r["data"].split("-"))) if r["data"] else "Senza data"
    unita = "" if parola else " " + (r["unita"] or "(unità non scritta)")
    nota = [f"{r['nome']}: {valore}{unita}{', unità dedotta' if r['dedotta'] else ''}", data]
    if r["foglio"]:
        nota.append(f"Sul foglio {r['foglio']}")
    if parola and protezione:
        nota.append(lim)
    if not parola:
        nota.append(STATI[stato] + (f", {lontano:.4g} {r['unita']} {'sopra il massimo' if b is not None and x > b else 'sotto il minimo'}" if lontano and stato != "attesa" else ""))
        nota.append(lim)
    nota += [CONTROLLI["claude"].replace("ati", "ato") if controllo == "claude" else "", *("Dubbio: " + d for d in dubbi), f"{titolo} ({r['documento']})"]
    return r | dict(gruppo=ambito(r["nome"]), misura=r["nome"].casefold(), titolo=titolo, nota=". ".join(n for n in nota if n), segno=stato,
                    controllo=controllo, origine=origine, limiti=limiti, descrizione=lim)


def tracce(righe, nome, H=40, scala=False):
    """[(chiave, voci, disegno)] su un solo asse degli anni, e l'asse. Senza data non c'è un posto sull'asse."""
    gruppi = defaultdict(list)
    for r in sorted((r for r in righe if r["data"]), key=lambda r: r["data"]):
        gruppi[nome(r)].append(r)
    if not gruppi:
        return [], []
    anni = [int(r["data"][:4]) for g in gruppi.values() for r in g]
    primo, ultimo = min(anni), max(anni)
    return [(k, g, grafici.traccia(g, primo, ultimo, k[0], H, scala)) for k, g in gruppi.items()], grafici.asse(primo, ultimo)


def grafico(valori, scritte, titoli, filtri, sesso=None, nascita=None, apparecchi=()):
    righe = list(valori)
    for d, numeri, parole in scritte:
        righe.extend(m | dict(documento=d["id"], stato="scritto") for m in numeri + parole)
    righe = [prepara(r, titoli[r["documento"]], sesso, nascita) for r in righe]
    righe.sort(key=lambda r: (r["data"] or "9999-99-99", r["misura"], r["unita"]))
    anni = {a: a for a in sorted({r["data"][:4] for r in righe if r["data"]}, reverse=True)}
    opzioni = dict(da=anni, a=anni, gruppo={k: k for k in ORDINE if any(r["gruppo"] == k for r in righe)},
                   misura=dict(sorted((r["misura"], r["nome"]) for r in righe)), controllo={k: v for k, v in CONTROLLI.items() if any(r["controllo"] == k for r in righe)})
    f = {k: filtri.get(k, "").strip() for k in (*opzioni, "stato")}
    f["misura"] = f["misura"].casefold()
    f = {k: v if v in opzioni.get(k, STATI) else "" for k, v in f.items()}
    scelte = [r for r in righe if all(not f[k] or f[k] == r[k] for k in ("gruppo", "misura", "controllo"))
              and (not f["da"] or (r["data"] or "") >= f["da"]) and (not f["a"] or "" < (r["data"] or "")[:4] <= f["a"])]
    quanti = Counter(r["segno"] for r in scelte)
    visibili = [r for r in scelte if f["stato"] in ("", r["segno"])]
    singolo = len({r["misura"] for r in visibili}) == 1
    linee, asse = tracce(visibili, lambda r: (r["nome"], "" if r["segno"] == "parole" else r["unita"] or "unità non scritta"), 240 if singolo else 40, singolo)
    # Gli andamenti degli apparecchi stanno sotto gli esami, sullo stesso asse degli anni ma mai nella stessa riga.
    vicini = []
    if not any(f[k] for k in ("stato", "gruppo", "misura", "controllo")):
        vicini = [(t, p) for t, punti in apparecchi if (p := [x for x in punti if (not f["da"] or x["data"][:4] >= f["da"]) and (not f["a"] or x["data"][:4] <= f["a"])])]
    if vicini:
        date_ = [r["data"][:4] for r in visibili if r["data"]] + [x["data"][:4] for _, p in vicini for x in p]
        primo, ultimo = int(min(date_)), int(max(date_))
        asse, linee = grafici.asse(primo, ultimo), [(k, g, grafici.traccia(g, primo, ultimo, k[0])) for k, g, _ in linee]
        vicini = [(corpo.TIPI[t], p[-1], corpo.scrivi(p[-1]["valore"], t), grafici.traccia(p, primo, ultimo, corpo.TIPI[t][0])) for t, p in vicini]
    gruppi = {k: sorted((x for x in linee if x[1][0]["gruppo"] == k), key=lambda x: (-len(x[1]), x[0])) for k in ORDINE}
    return dict(f=f, opzioni=opzioni, totale=len(righe), righe=visibili, singolo=singolo, quanti=quanti, scelte=len(scelte), stati=STATI, segno=grafici.segno,
                gruppi={k: v for k, v in gruppi.items() if v}, asse=asse, vicini=vicini, senza_data=[r for r in visibili if not r["data"]])


def immagini_nel_tempo(visibili, esame):
    segni = {"immagini": "ok", "referto": "entro", "citata": "senza"}
    voci = []
    for d in visibili:
        for y in json.loads(d["immagini_mediche"]):
            data = y.get("data") or d["data"]
            if data and esame in ("", y["esame"]):
                voci.append(dict(data=data, valore="", limiti={}, origine="nessuna", documento=d["id"], segno=segni[y["contiene"]], esame=y["esame"],
                                 nota=". ".join(x for x in (clinica.ESAMI[y["esame"]] + (f": {y['zona']}" if y.get("zona") else ""), ".".join(reversed(data.split("-"))), clinica.CONTIENE[y["contiene"]], d["titolo"]) if x)))
    linee, asse = tracce(voci, lambda r: (clinica.ESAMI[r["esame"]],))
    return dict(linee=sorted(linee, key=lambda x: list(clinica.ESAMI.values()).index(x[0][0])), asse=asse, segno=grafici.segno, segni=segni)


def nastro(anni, scelto):
    """Le colonne degli anni da cui si sceglie, senza salti: [(anno, quanti, altezza in centesimi)], l'anno scelto e le sue voci."""
    numeri = sorted(int(a) for a in anni if a.isdigit())
    tutti = [str(a) for a in range(numeri[0], numeri[-1] + 1)] if numeri and numeri[-1] - numeri[0] < 60 else [str(a) for a in numeri]
    tutti += ["Senza data"] if "Senza data" in anni else []
    alto = max(map(len, anni.values()), default=1)
    scelto = scelto if scelto in (*anni, "tutti") else str(numeri[-1]) if numeri else "tutti"
    return dict(nastro=[(a, len(anni.get(a, ())), round(100 * len(anni.get(a, ())) / alto)) for a in tutti], anno=scelto,
                voci=[v for a, g in anni.items() for v in g] if scelto == "tutti" else anni[scelto])


def cartella(c, persona, sezione, filtri):
    docs = c.execute("""SELECT * FROM documento d WHERE stato IN ('archiviato','mancante') AND
        (area='Salute' OR immagini_mediche<>'[]' OR clinica<>'{}'
         OR EXISTS(SELECT 1 FROM valore WHERE documento=d.id AND stato<>'scartato'))
        ORDER BY data IS NULL, data DESC, id DESC""").fetchall()
    fam = persone.elenco(c)
    brevi = {f["nome"]: f["breve"] for f in fam}
    # Anche due persone esterne alla famiglia hanno cartelle distinte.
    chi = {d["id"]: [brevi.get(p, p) for p in persone.di(d)] for d in docs}
    singoli = {id_: nomi[0] if len(nomi) == 1 else persone.COMUNE for id_, nomi in chi.items()}
    presenti = Counter(singoli.values())
    familiari = [f["breve"] for f in persone.famiglia(c)]
    scelte = familiari + sorted({p for nomi in chi.values() for p in nomi} - set(familiari))
    if persone.COMUNE in presenti or not scelte:
        scelte.append(persone.COMUNE)
    da_vedere = salute.scritte(c)
    registrati = [dict(v) for v in c.execute("SELECT * FROM valore WHERE stato<>'scartato' ORDER BY data,id") if v["documento"] in singoli]
    code = Counter(singoli[v["documento"]] for v in registrati if v["stato"] == "proposto")
    for d, n, _ in da_vedere:
        if d["id"] in singoli:
            code[singoli[d["id"]]] += len(n)
    persona = persone.scelta(persona, fam, scelte)
    if persona not in scelte:
        persona = max(scelte, key=lambda p: (code[p] if sezione == "confermare" else 0, presenti[p]))
    suoi = {id_ for id_, p in singoli.items() if p == persona}
    visibili = [d for d in docs if d["id"] in suoi or persona in chi[d["id"]]]
    esame = filtri.get("esame", "")
    if not sezione and "esame" in filtri:
        sezione = "immagini"
    if sezione not in SEZIONI:
        sezione = "riepilogo"

    def via(s, **kw):
        return "/salute?" + urlencode(dict(persona=persona, sezione=s) | kw)

    scritte = [(d, n, p) for d, n, p in da_vedere if d["id"] in suoi]
    valori = [v for v in registrati if v["documento"] in suoi]
    proposti = defaultdict(list)
    for v in valori:
        if v["stato"] == "proposto":
            proposti[v["documento"]].append(v)
    fogli = [(d, len(n)) for d, n, _ in scritte if n]
    intero = next((x["nome"] for x in fam if x["breve"] == persona), persona)
    misurate = corpo.ci_sono(c)
    sezioni = {k: v for k, v in SEZIONI.items() if k != "corpo" or intero in misurate or not misurate and persona != persone.COMUNE}
    if sezione not in sezioni:
        sezione = "riepilogo"
    dati = dict(persone=scelte, persona=persona, sezione=sezione, sezioni=sezioni, via=via, attesa=code[persona], code=code,
                documenti=visibili, barra=grafici.barra)
    if sezione == "confermare":
        return dati | dict(verificati=[(d, n) for d, n in salute.verificati(c) if d["id"] in suoi], fogli=fogli, referti=[(d, proposti[d["id"]]) for d in visibili if d["id"] in proposti])
    if sezione == "documenti":
        tipo = filtri.get("tipo", "")
        scelta = [d for d in visibili if not tipo or (d["categoria"] or "Altro") == tipo]
        return dati | dict(tipi=sorted({d["categoria"] or "Altro" for d in visibili}), tipo=tipo, **nastro(per_anno(scelta, lambda d: d), filtri.get("anno", "")))
    if sezione == "corpo":
        return dati | corpo.vista(c, intero, filtri.get("periodo", "")) | dict(collegamenti=[x | {"chiave": k} for k, x in corpo.collegamenti(c).items()], disegna=grafici.andamento, intero=intero, numero_di=lambda t: lambda v: corpo.scrivi(v, t), FONTI=corpo.FONTI, PRIME=corpo.PRIME)
    if sezione == "immagini":
        esame = esame if esame in clinica.ESAMI else ""
        quanti, gruppi = clinica.immagini(visibili, esame)
        return dati | dict(esame=esame, esami=clinica.ESAMI, contiene=clinica.CONTIENE, quanti_esami=quanti,
                           con_immagini=sum(d["immagini_mediche"] != "[]" for d in visibili),
                           immagini=gruppi, **immagini_nel_tempo(visibili, esame))

    if sezione == "valori":
        chi_e = next((x for x in fam if x["breve"] == persona), {})
        return dati | grafico(valori, scritte, {d["id"]: d["titolo"] for d in visibili}, filtri, chi_e.get("sesso"), chi_e.get("nascita"),
                              [(t, [x | {"porta": via("corpo")} for x in p]) for t, p in corpo.nel_tempo(c, intero)])
    detti = clinica.raccogli(visibili, {})
    if sezione == "cure":
        def ultimo_foglio(gruppo):
            return max((f["documento"] for f in gruppo), key=lambda d: d["data"] or "")

        terapie = sorted(detti["farmaci"], key=lambda g: ultimo_foglio(g)["data"] or "", reverse=True)
        voci = [("diagnosi", x, x[1][0]) for x in detti["diagnosi"]] + [("farmaci", g, g[0]["documento"]) for g in detti["farmaci"]]
        return dati | dict(detti=detti, **nastro(per_anno(voci, lambda x: x[2]), filtri.get("anno", "")))

    serie = defaultdict(list)
    for r in valori:
        if r["stato"] == "confermato":
            r = salute.leggibile(r)
            serie[r["nome"].casefold(), r["unita"]].append(r)
    recenti = [salute.ultimo(g) for g in serie.values()]
    return dati | dict(quadro=quadro.leggi(c, persona, visibili), da_leggere=len(suoi.intersection(salute.da_leggere(c))) if impostazioni.acceso(c, "leggi_esami") else 0,
                       numeri=len(valori) + sum(n for _, n in fogli), recenti=recenti,
                       anomalie=[r for r in recenti if salute.fuori(r)],
                       senza=sum(r["minimo"] is None and r["massimo"] is None for r in recenti),
                       parole=sum(len(p) for _, _, p in scritte), dubbi=len(detti["dubbi"]), tempo=cronologia(visibili, via),
                       visite=[d for d in visibili if "visit" in (d["categoria"] or "").lower() or "visit" in (d["tipo"] or "").lower()][:4])
