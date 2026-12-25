"""Esami per immagini e dati clinici, letti dalle schede. Tutto inventato."""
import re

import pytest
from conftest import pdf, scheda
from test_web import app, dentro, fuori  # noqa: F401

from portale import clinica, db, panoramica, persone, quadro, salute, vista_salute
from portale.archivio import Archivio

MED = {"area": "Salute", "categoria": "Referti", "percorso": "04 Salute/Referti/x.pdf", "sensibile": True, "tipo": "Referto"}


@pytest.fixture
def metti(app, pl):
    def f(n=1, **k):
        Archivio(app.state.c, pl).importa(scheda(n, testo=str(n), **k), pdf(str(n)))
    return f


def foto(esame, contiene, **k):
    return {"esame": esame, "contiene": contiene, **k}


def sezione(testo, id_):
    return testo.split(f'<section id="{id_}">')[1].split("</section>")[0] if f'<section id="{id_}">' in testo else ""


def test_le_parole_sconosciute_valgono_il_meno():
    x = clinica.norma_immagini([foto("Radiografia", "Immagini", zona=" alluce  sinistro ", data="2021-02-30"), foto("scintigrafia", "boh"), "x", None])
    assert x == [{"esame": "radiografia", "contiene": "immagini", "zona": "alluce sinistro", "data": None}, {"esame": "altro", "contiene": "citata", "zona": "", "data": None}]
    assert clinica.norma_immagini("radiografia") == [] and clinica.norma(None) == clinica.norma([]) == {}


def test_i_dati_che_mancano_non_si_inventano():
    x = clinica.norma({"farmaci": [{"nome": "Provamicina"}, {"dose": "10 mg"}], "misure": [{"nome": "Peso", "valore": 70.5}, {"nome": "Esito", "valore": "< 5"}, {"nome": "Zero", "valore": 0},
                       {"nome": "Vuota"}, {"nome": "Infinita", "valore": float("inf")}, {"nome": "Falsa", "valore": True}], "diagnosi": ["", 3]})
    assert x["farmaci"] == [{"nome": "Provamicina", "dose": "", "data": None}]
    assert [(m["nome"], m["valore"], m["unita"], m["data"]) for m in x["misure"]][:3] == [("Peso", 70.5, "", None), ("Esito", "< 5", "", None), ("Zero", 0, "", None)]
    assert "Vuota" not in str(x) and "Falsa" not in str(x) and "allergie" not in x and "diagnosi" not in x


def test_il_filtro_separa_immagini_referti_e_citazioni(dentro, metti):
    metti(1, **MED, titolo="Lettera del medico", immagini_mediche=[foto("radiografia", "citata", zona="alluce"), foto("risonanza", "citata")])
    metti(2, **MED, titolo="Esito risonanza", immagini_mediche=[foto("risonanza", "referto", data="2020-05-04")])
    metti(3, **MED, titolo="Stampa ecografia", immagini_mediche=[foto("ecografia", "immagini")])
    tutto = sezione(dentro.get("/salute?sezione=immagini").text, "immagini")
    assert "Tutti (3)" in tutto and "Radiografie (1)" in tutto and "Risonanze (2)" in tutto and "TAC (0)" in tutto
    tutto = tutto[tutto.index("colonne-salute"):]
    assert tutto.index("Stampa ecografia") < tutto.index("Esito risonanza") < tutto.index("Lettera del medico")
    raggi = sezione(dentro.get("/salute?esame=radiografia").text, "immagini")
    assert "Solo citazioni." in raggi and "Lettera del medico" in raggi and "Esito risonanza" not in raggi and "Con le immagini" not in raggi and "Risonanza" not in raggi.split("</nav>")[1]
    ris = sezione(dentro.get("/salute?esame=risonanza").text, "immagini")
    assert "non ci sono le immagini, solo i referti e documenti che ne parlano" in ris and "4 maggio 2020" in ris
    assert "Nessun documento in archivio" in sezione(dentro.get("/salute?esame=tac").text, "immagini")
    assert "Tutti (3)" in dentro.get("/salute?esame=<script>").text


def test_senza_allergie_non_si_dice_che_non_ce_ne_sono(dentro, metti):
    metti(1, **MED, clinica={"diagnosi": ["Prova di diagnosi"]})
    t = sezione(dentro.get("/salute?sezione=cure").text, "clinica")
    assert "Nessun documento letto ne parla. Non vuol dire che non ci siano allergie." in t
    metti(2, **MED, clinica={"allergie": ["Polvere di prova"], "dubbi": ["Data illeggibile"]})
    t = sezione(dentro.get("/salute?sezione=cure").text, "clinica")
    assert "Polvere di prova" in t and "Nessun documento letto" not in t and "Dubbi di lettura" in t and "Data illeggibile" in t


def test_misure_con_piu_date_e_senza_quelle_gia_confermate(dentro, metti, app):
    metti(1, **MED, clinica={"misure": [{"nome": "Peso", "valore": 81, "data": "2019-01-02"}, {"nome": "peso", "valore": 79.5, "data": "2020-01-02"}, {"nome": "Peso", "valore": 78, "unita": "kg", "data": "2021-01-02"},
                                        {"nome": "Glucosio", "valore": 5, "data": "2020-01-02"}]})
    app.state.c.execute("INSERT INTO valore(documento,data,nome,valore,unita,stato) VALUES('DOC-000001','2020-01-02','Glucosio',5,'','confermato')")
    t = sezione(dentro.get("/salute?sezione=valori&stato=attesa").text, "valori")
    tabella = t.split("<tbody>")[1].split("</tbody>")[0]
    assert "Glucosio" not in tabella and tabella.count("<tr>") == 3
    assert tabella.index("79.5") < tabella.index("81") and "78 kg" in tabella
    assert t.count("data-nota=") == 3 and t.count('class="eventi"') == 2  # stesso esame, due unità: due righe


def test_ogni_persona_vede_i_suoi(dentro, metti, app):
    persone.imposta(app.state.c, [{"nome": "Mario Prova"}, {"nome": "Lia Prova"}])
    metti(1, **MED, persone=["Mario Prova"], clinica={"farmaci": [{"nome": "Provamicina"}]})
    metti(2, **MED, persone=["Lia Prova"], clinica={"farmaci": [{"nome": "Finfolina"}]})
    metti(3, **MED, persone=["Mario Prova", "Lia Prova"], clinica={"farmaci": [{"nome": "Duerina"}]})
    t = sezione(dentro.get("/salute?persona=Mario&sezione=cure").text, "clinica")
    assert "Provamicina" in t and "Finfolina" not in t and "documento di Mario Prova e Lia Prova" in t


def test_una_scheda_nuova_aggiorna_e_toglie(arc):
    arc.importa(scheda(1, testo="1", **MED, clinica={"allergie": ["Polvere"]}, immagini_mediche=[foto("tac", "citata")]), pdf("1"))
    assert "Polvere" in arc.prendi("DOC-000001")["clinica"]
    arc.importa(scheda(1, testo="1", **MED), None)
    d = arc.prendi("DOC-000001")
    assert d["clinica"] == "{}" and d["immagini_mediche"] == "[]"


def test_chi_aveva_gia_le_schede_le_riceve_di_nuovo(tmp_path):
    p = tmp_path / "vecchio.db"
    c = db.prepara(p)
    for n, area in enumerate(("Salute", "Altre persone", "Casa")):
        c.execute("INSERT INTO documento(id,paperless_id,titolo,area,categoria,stato,impronta,aggiunto,modificato) VALUES(?,?,?,?,'x','archiviato','abc','','')", (f"DOC-{n}", n, "x", area))
    c.execute("ALTER TABLE documento DROP COLUMN clinica")
    c.close()
    c = db.prepara(p)
    assert [r[0] for r in c.execute("SELECT impronta FROM documento ORDER BY id")] == [None, None, "abc"]
    c.execute("UPDATE documento SET impronta='abc'")
    c.close()
    assert [r[0] for r in db.prepara(p).execute("SELECT impronta FROM documento")] == ["abc"] * 3


FOGLIO = {"dubbi": ["zinco del 03.02.2019: 8 o 9", "manca un'unità di misura"], "misure": [
    {"nome": "Rame", "valore": 4.5, "data": "2019-02-03"}, {"nome": "Zinco", "valore": 8, "data": "2019-02-03"}, {"nome": "Zinco", "valore": 7, "data": "2020-02-03"},
    {"nome": "Tampone", "valore": "negativo", "data": "2020-02-03"}, {"nome": "fattore Z anti XY", "valore": 2, "data": "2020-02-03"}]}


def test_le_misure_si_confermano_un_giorno_alla_volta(dentro, metti, app):
    c = app.state.c
    metti(1, **MED, clinica=FOGLIO)
    c.execute("INSERT INTO valore(documento,data,nome,valore,unita,massimo,stato) VALUES('DOC-000001','2020-02-03','Fattore Z: anti-XY',2,'',5,'confermato')")
    (_, numeri, parole), = salute.scritte(c)
    assert [(m["n"], bool(m["dubbi"])) for m in numeri] == [(0, False), (1, True), (2, False)] and [m["nome"] for m in parole] == ["Tampone"]
    assert "3 valori da confermare" in dentro.get("/salute").text
    t = dentro.get("/salute/misure/DOC-000001").text
    assert t.count(" checked") == 2 and "zinco del 03.02.2019" in t and "negativo" in t
    g = t.split('name="csrf" value="')[1].split('"')[0]
    dentro.post("/salute/misure/DOC-000001", data={"csrf": g, "scelta": ["0|Rame"], "valore-0": "4,6", "unita-0": "", "valore-1": "8", "unita-1": ""})
    v = c.execute("SELECT * FROM valore WHERE nome='Rame'").fetchone()
    assert (v["valore"], v["unita"], v["minimo"], v["massimo"], v["stato"]) == (4.6, "", None, None, "confermato")
    assert [m["n"] for m in salute.scritte(c)[0][1]] == [1, 2]
    dentro.post("/salute/misure/DOC-000001", data={"csrf": g, "scarta": "1|Zinco", "valore-1": "8", "unita-1": ""})
    assert [m["n"] for m in salute.scritte(c)[0][1]] == [2] and c.execute("SELECT count(*) FROM valore WHERE stato='confermato'").fetchone()[0] == 2
    dentro.post("/salute/misure/DOC-000001", data={"csrf": g, "scelta": ["2|Rame"], "valore-2": "7", "unita-2": ""})  # la scheda è cambiata: non si registra niente
    assert [m["n"] for m in salute.scritte(c)[0][1]] == [2]
    t = sezione(dentro.get("/salute?sezione=valori&misura=rame&controllo=confermato").text, "valori")
    assert "Rame" in t and "4.6" in t and "Senza intervallo" in t and "Nella norma" not in t


def test_il_riquadro_dice_quanta_cartella_c_e(dentro, metti, app):
    metti(1, **MED, clinica=FOGLIO)
    metti(2, **MED | {"categoria": "Esami di laboratorio"})
    x = salute.cartella(app.state.c)
    assert (x[None]["documenti"], x[None]["esami"], x[None]["valori"], x[None]["controllare"], x[None]["parole"]) == (2, 1, 5, 4, 1)
    t = dentro.get("/").text
    assert "4 da controllare" in t and "e 5 valori" in t and "valori confermati fuori" not in t
    assert [k for k, *_, dove in panoramica.da_controllare(app.state.c) if "misure:DOC-000001" in k]


def test_la_verifica_di_claude_si_annulla(metti, app):
    c = app.state.c
    metti(1, **MED, clinica=FOGLIO)
    salute.conferma_scritte(c, "DOC-000001", [{"n": 0, "nome": "Rame", "data": None, "valore": 4.5, "unita": ""}], chi="Claude")
    salute.conferma_scritte(c, "DOC-000001", [{"n": 2, "nome": "Zinco", "data": None, "valore": 7, "unita": ""}])
    assert [(d["id"], n) for d, n in salute.verificati(c)] == [("DOC-000001", 1)]
    assert salute.annulla_verifica(c, "DOC-000001") == 1 and salute.verificati(c) == []
    assert [m["nome"] for m in salute.scritte(c)[0][1]] == ["Rame", "Zinco", "fattore Z anti XY"]  # quello confermato dall'utente resta


def test_anno_e_sesso_restano_quando_si_cambia_il_nome(app):
    c = app.state.c
    persone.salva_persona(c, "", "Mario Prova", "", False, "1980-05-06", "m")
    persone.salva_persona(c, "Mario Prova", "Mario Provetti", "Mario", False, "1980-05-06", "m")
    f, = persone.famiglia(c)
    assert (f["nascita"], f["sesso"], f["noti"]) == ("1980-05-06", "m", ["Mario Prova"])


def test_le_misure_rilette_entrano_da_sole(metti, app):
    c = app.state.c
    g, v = "2018-04-05", {"verificato": "Claude"}
    metti(1, **MED, clinica={"misure": [{"nome": "Rame", "valore": 4, "unita": "u", "minimo": 1, "massimo": 3, "data": g, "pagina": 1} | v]})
    schede = {"misure": [{"nome": "Rame", "valore": 4, "data": g, "ripete": "DOC-000001"} | v, {"nome": "Emoglobina", "originale": "Hb", "valore": 11.5, "unita_dedotta": "g/dl", "data": g} | v,
                         {"nome": "Zinco", "valore": 8, "data": g, "dubbio": "8 o 9"} | v, {"nome": "Tampone", "valore": "negativo", "data": g} | v, {"nome": "Boro", "valore": 2} | v]}
    metti(2, **MED, clinica=schede)
    r = {(x["documento"], x["nome"]): dict(x) for x in c.execute("SELECT * FROM valore")}
    assert set(r) == {("DOC-000001", "Rame"), ("DOC-000002", "Emoglobina")} and all(x["verificato"] == "Claude" and x["stato"] == "confermato" for x in r.values())
    assert salute.fuori(r["DOC-000001", "Rame"]) and r["DOC-000002", "Emoglobina"]["unita"] == ""
    x = salute.leggibile(r["DOC-000002", "Emoglobina"])
    assert (x["valore"], x["unita"], x["dedotta"], x["foglio"]) == (115, "g/L", True, "11.5")
    (_, numeri, parole), = salute.scritte(c)
    assert [(m["nome"], m["dubbi"]) for m in numeri] == [("Zinco", ["8 o 9"]), ("Boro", [])] and [m["nome"] for m in parole] == ["Tampone"]
    salute.annulla_verifica(c, "DOC-000002")
    metti(2, **MED, titolo="Cambiato", clinica=schede)  # la scheda torna dal PC: l'annullamento resta
    assert salute.verificati(c)[0][0]["id"] == "DOC-000001" and len(salute.verificati(c)) == 1


def test_una_lettura_gia_confermata_non_si_raddoppia(metti, app):
    c = app.state.c
    m = {"nome": "Fattore Z: anti-XY", "originale": "Fz", "valore": 2, "data": "2018-04-05"}
    metti(1, **MED, clinica={"misure": [m]})
    c.execute("INSERT INTO valore(documento,data,nome,valore,unita,stato) VALUES('DOC-000001','2018-04-05','Fz',2,'','confermato')")
    metti(1, **MED, titolo="Cambiato", clinica={"misure": [m | {"verificato": "Claude"}]})
    assert [(x["nome"], x["verificato"]) for x in c.execute("SELECT * FROM valore")] == [("Fz", "")]


def test_la_protezione_del_vaccino_non_e_un_limite():
    x = salute.leggibile({"nome": "Epatite B: anti-HBs", "valore": 1, "unita": "u", "minimo": 9, "massimo": None})
    assert "protezione del vaccino" in vista_salute.prepara(x | {"valore": ">9", "stato": "scritto", "data": None, "documento": "DOC-1"}, "Foglio")["nota"]
    assert x["protezione"] == 9 and not salute.fuori(x) and salute.leggibile({"nome": "Ematocrito", "valore": 41, "unita": "%"})["valore"] == 0.41


@pytest.mark.parametrize("nome,id_", [("riepilogo", "riepilogo"), ("valori", "valori"), ("cure", "clinica"),
                                      ("immagini", "immagini"), ("documenti", "documenti"), ("confermare", "confermare")])
def test_sezioni_e_ancore(dentro, metti, nome, id_):
    metti(1, **MED, clinica=FOGLIO)
    t = dentro.get("/salute?sezione=" + nome).text
    assert sezione(t, id_) and t.count("<section ") == 1
    assert f'sezione={nome}" aria-current="page"' in t
    assert 'style="' not in t and "<script>" not in t
    base = dentro.get("/salute").text
    for k in ("valori", "immagini", "confermare"):
        assert f'sezione={k}" id="{k}" data-vecchia' in base
    assert sezione(dentro.get("/salute?sezione=inesistente").text, "riepilogo")


def note(t):
    return re.findall(r'data-nota="([^"]+)"', sezione(t, "valori"))


def test_un_segno_per_lettura_filtri_e_ritorno(app, dentro, metti):
    metti(1, **MED, titolo="Referto A", clinica=FOGLIO)
    metti(2, **MED, titolo="Referto B")
    c = app.state.c
    v = dict(data="2020-02-03", nome="Zinco", valore=7, unita="", minimo=1, massimo=5)
    salute.proponi(c, "DOC-000001", [v])
    salute.proponi(c, "DOC-000002", [v, v | dict(nome="Rame", valore=2)])
    salute.conferma_referto(c, "DOC-000002")
    c.execute("UPDATE valore SET verificato='Claude' WHERE documento='DOC-000002'")
    base = "/salute?sezione=valori"
    t = dentro.get(base).text
    n = note(t)
    assert len(n) == len(set(n)) == 7 and t.count('class="eventi"') == 4  # una riga per esame, tutte sullo stesso asse
    assert 'class="punto fuori"' in t and 'class="punto attesa"' in t and 'class="punto"' in t and 'class="parola"' in t
    assert "Senza intervallo" in t and "Nella norma" not in t
    assert sum("negativo" in x for x in n) == 1 and sum("Fuori intervallo, 2" in x for x in n) == 1
    assert all("Fuori intervallo" not in x for x in n if "Da confermare" in x)
    f = "&da=2020&a=2020&gruppo=Vitamine+e+minerali&misura=zinco"
    filtrato = dentro.get(base + f + "&stato=fuori&controllo=claude").text
    assert len(note(filtrato)) == 1 and "Verificato da Claude" in note(filtrato)[0] and "DOC-000002" in note(filtrato)[0]
    assert "ritorno=%2Fsalute%3Fsezione%3Dvalori" in filtrato
    assert len(note(dentro.get(base + f + "&stato=attesa").text)) == 1 and not note(dentro.get(base + f + "&stato=ok").text)
    assert len(note(dentro.get(base + "&stato=attesa").text)) == 4 and len(note(dentro.get(base + "&stato=parole").text)) == 1
    assert "1 fuori intervallo" in dentro.get("/salute").text


def test_soglia_indicativa_solo_con_unita_mai_nei_conteggi(app, dentro, metti, monkeypatch):
    from portale import soglie
    richieste = []

    def trova(nome, unita, sesso=None, eta=None):
        richieste.append((nome, unita))
        return dict(minimo=2, massimo=5, fonte="Fonte di prova", indirizzo="https://example.invalid")

    monkeypatch.setattr(soglie, "trova", trova)
    metti(1, **MED)
    c = app.state.c
    v = dict(data="2023-01-08", nome="Rame", valore=8, unita="u")
    salute.proponi(c, "DOC-000001", [v, v | dict(unita=""), v | dict(unita="U", massimo=12)])
    salute.conferma_referto(c, "DOC-000001")
    assert "0 fuori intervallo" in dentro.get("/salute").text
    assert not panoramica.persone_salute(c)[""]["fuori"] and not richieste
    t = dentro.get("/salute?sezione=valori&misura=rame").text
    assert richieste == [("Rame", "u")] and t.count('class="eventi"') == 3
    assert 'class="fascia indicativa"' in t and 'class="fascia laboratorio"' in t
    assert sum("soglia indicativa (Fonte di prova)" in x for x in note(t)) == 1
    assert sum("unità non scritta" in x and "Senza intervallo" in x for x in note(t)) == 1
    assert all("Fuori intervallo" not in x for x in note(t))
    assert len(note(dentro.get("/salute?sezione=valori&stato=oltre").text)) == 1
    assert len(note(dentro.get("/salute?sezione=valori&stato=ok").text)) == 1


def test_separa_persone_proposte_schede_e_documenti(app, dentro, metti):
    c = app.state.c
    persone.imposta(c, [{"nome": "Alfa Prova"}, {"nome": "Beta Prova"}])
    for n, p in enumerate(("Alfa", "Beta"), 1):
        metti(n, **MED, titolo=f"Foglio {p}", persone=[p + " Prova"], clinica=FOGLIO)
        salute.proponi(c, f"DOC-{n:06d}", [dict(data="2022-02-01", nome="Esempio", valore=n)])
    for k in ("valori", "documenti", "confermare"):
        t = dentro.get("/salute?persona=Alfa&sezione=" + k).text
        assert "Foglio Alfa" in t and "Foglio Beta" not in t
    assert len(note(dentro.get("/salute?persona=Beta&sezione=valori").text)) == 6


def test_anni_senza_data_e_limite_singolo(dentro, metti, app):
    metti(1, **MED, clinica={"misure": [dict(nome="Altro", valore=7), dict(nome="Esito", valore="assente")]})
    salute.proponi(app.state.c, "DOC-000001", [dict(nome="Rame", data="2022-01-01", valore=2, minimo=4)])
    via = "/salute?sezione=valori"
    t = dentro.get(via).text
    assert len(note(t)) == 1 and "Senza data: " in t and "Altro, 7" in t and "Esito, assente" in t
    t = dentro.get(via + "&da=2022&a=2022&stato=attesa").text
    assert len(note(t)) == 1 and "minimo 4" in note(t)[0] and "massimo" not in note(t)[0] and ">2022</text>" in t and "Senza data: " not in t


def test_unita_nello_stesso_foglio_e_correzioni(app, dentro, metti):
    c = app.state.c
    m = dict(nome="Rame", data="2024-03-02", valore=8)
    metti(1, **MED, clinica={"misure": [m, m | dict(unita="g", valore=9), m | dict(valore="tracce")]})
    salute.proponi(c, "DOC-000001", [m | dict(unita="g", valore=9)])
    t = dentro.get("/salute?sezione=valori").text
    assert len(note(t)) == 3 and "tracce" in t
    salute.conferma_scritte(c, "DOC-000001", [m | dict(n=0, unita="mg")])
    assert not salute.scritte(c)[0][1]
    assert len(note(dentro.get("/salute?sezione=valori").text)) == 3


def test_molti_segni_sullo_stesso_giorno(dentro, metti):
    metti(1, **MED, clinica={"misure": [dict(nome=f"Voce {i}", data="2023-10-03", valore=3) for i in range(350)]})
    t = dentro.get("/salute?sezione=valori").text
    assert len(note(t)) == t.count('class="eventi"') == 350 and "Altri" in t and 'class="fascia' not in t
    assert 'class="punto fuori"' not in t and 'class="tratto"' not in t


def test_documenti_per_anno_e_filtro(dentro, metti):
    metti(1, **MED, titolo="Visita prima", data="2021-10-02")
    metti(2, **MED | {"categoria": "Radiologia"}, titolo="Immagine seconda", data="2024-11-02")
    t = dentro.get("/salute?sezione=documenti&tipo=Referti&anno=2021").text
    assert 'anno=2021&amp;tipo=Referti" aria-current="page"' in t and "Visita prima" in t and "Immagine seconda" not in t
    assert "/documento/DOC-000001?ritorno=" in t


def test_due_numeri_uguali_lo_stesso_giorno_stanno_accanto(dentro, metti):
    m = dict(nome="Rame", data="2023-10-03", valore=3)
    metti(1, **MED, clinica={"misure": [m]})
    metti(2, **MED, clinica={"misure": [m]})
    t = dentro.get("/salute?sezione=valori").text
    assert "translate(0)" in t and "translate(12)" in t and 'class="tratto"' not in t


def test_la_verifica_si_annulla_dalla_pagina(dentro, metti, app):
    metti(1, **MED, clinica={"misure": [dict(nome="Rame", data="2023-10-03", valore=3, verificato="Claude"), dict(nome="Esito", data="2023-10-03", valore="assente", verificato="Claude")]})
    t = dentro.get("/salute?sezione=confermare").text
    assert "/salute/verifica/DOC-000001/annulla" in t
    assert all("Verificato da Claude" in x for x in note(dentro.get("/salute?sezione=valori").text))
    salute.annulla_verifica(app.state.c, "DOC-000001")
    assert not any("Verificato da Claude" in x for x in note(dentro.get("/salute?sezione=valori").text))


def test_il_quadro_cita_i_documenti_e_dice_quando_e_superato(dentro, metti, app):
    c = app.state.c
    persone.imposta(c, [{"nome": "Mario Prova"}, {"nome": "Lia Prova"}])
    metti(1, **MED, persone=["Mario Prova"])
    f = {"testo": "Frase inventata", "documenti": ["DOC-000001"], "fonti": [0]}
    dati = {"data": "2026-01-02", "quadro": "Tutto inventato.", "passo": f, "bene": f, "domande": [f], "limiti": [f], "fonti": [{"nome": "Fonte finta", "url": "https://esempio.test/"}],
            "punti": [{"titolo": "Punto finto", "natura": "Scritto dai medici", "breve": "Breve", "consiglio": "Prova", "perche": "Perché", "attenzione": "Mai", "dettagli": [f]}]}
    with pytest.raises(ValueError):
        quadro.salva(c, "Mario", dati | {"passo": f | {"documenti": ["DOC-000999"]}}, ["DOC-000001"])
    with pytest.raises(ValueError):
        quadro.salva(c, "Mario", dati | {"fonti": [{"nome": "x", "url": "javascript:1"}]}, ["DOC-000001"])
    quadro.salva(c, "Mario", dati, ["DOC-000001"])
    t = dentro.get("/salute?persona=Mario").text
    assert 'id="quadro"' in t and "Punto finto" in t and '/documento/DOC-000001?ritorno=' in t and 'href="https://esempio.test/"' in t and "dopo questa analisi" not in t
    assert 'id="quadro"' not in dentro.get("/salute?persona=Lia").text and 'id="quadro"' not in dentro.get("/salute?persona=Mario&sezione=valori").text
    metti(2, **MED, persone=["Mario Prova"])
    assert "È arrivato un documento nuovo" in dentro.get("/salute?persona=Mario").text
