import json
import re

import pytest

from conftest import pdf, scheda
from portale import fissi, imposte, persone
from test_web import app, dentro, fuori  # noqa: F401
from portale.archivio import Archivio, Rifiutato

RIGHE = [{"nome": "Mario Prova"}, {"nome": "Lina Bianchi Prova"}, {"nome": "Ivo Prova", "figlio": "si"}]
FAM = [{"nome": r["nome"], "breve": r["nome"].split()[0], "figlio": bool(r.get("figlio"))} for r in RIGHE]


@pytest.mark.parametrize("scritto, atteso", [
    (["Prova Mario"], ["Mario Prova"]), (["Signor Mario PROVA"], ["Mario Prova"]), (["Ivo"], ["Ivo Prova"]), (["Prova Bianchi Lina", "Lina Prova"], ["Lina Bianchi Prova"]),
    (["Mario e Lina Prova"], ["Mario Prova", "Lina Bianchi Prova"]), (["Prova, Mario"], ["Mario Prova"]), (["Clara Prova"], ["Clara Prova"]), (["Famiglia Prova"], ["Famiglia Prova"]), (None, [])])
def test_nomi_uniformi(scritto, atteso):
    assert persone.norma(scritto, FAM) == atteso


@pytest.mark.parametrize("nomi, quale", [
    (["Mario Prova"], "Mario"), (["Mario Prova", "Ivo Prova"], "comune"), ([], "comune"), (["Famiglia Prova"], "comune"), (["Prova"], "comune"), (["Clara Prova"], "altri"), (["Mario Prova", "Clara Prova"], "Mario")])
def test_ogni_spesa_sta_in_un_gruppo_solo(nomi, quale):
    assert persone.gruppo(nomi, FAM) == quale
    assert sum(persone.solo(nomi, k, FAM) for k in ("Mario", "Lina", "Ivo", "comune", "altri")) == 1
    assert persone.riguarda(nomi, "Ivo", FAM) == ("Ivo Prova" in nomi) and persone.riguarda(nomi, "", FAM)


def test_la_famiglia_riscrive_i_nomi_gia_presenti(c, metti):
    metti(1, persone=["Prova Mario"]), metti(2, persone=["Ivo"])
    fissi.aggiungi(c, {"tipo": "Cassa malati", "persona": "Prova Mario", "importo": "300", "ogni": 1})
    persone.imposta(c, RIGHE)
    assert [json.loads(r[0]) for r in c.execute("SELECT persone FROM documento ORDER BY id")] == [["Mario Prova"], ["Ivo Prova"]]
    assert c.execute("SELECT persona FROM fisso").fetchone()[0] == "Mario Prova"
    persone.imposta(c, [{"nome": "Mario Nuovo", "prima": "Mario Prova"}, *RIGHE[1:]])
    assert json.loads(c.execute("SELECT persone FROM documento WHERE id='DOC-000001'").fetchone()[0]) == ["Mario Nuovo"] and c.execute("SELECT persona FROM fisso").fetchone()[0] == "Mario Nuovo"
    with pytest.raises(Rifiutato):
        persone.imposta(c, [{"nome": "Mario Uno"}, {"nome": "Mario Due"}])


def test_la_correzione_resta_quando_il_pc_rimanda_la_scheda(c, pl, metti):
    persone.imposta(c, RIGHE)
    metti(1, persone=["Mario"])
    persone.correggi(c, "DOC-000001", ["Lina Bianchi Prova"])
    Archivio(c, pl).importa(scheda(1, testo="1", persone=["Prova Mario"], motivi_verifica=["altro"]), None)
    assert json.loads(c.execute("SELECT persone FROM documento").fetchone()[0]) == ["Lina Bianchi Prova"]


def test_imposte_dice_chi_manca_tra_i_coniugi(c, metti):
    persone.imposta(c, RIGHE)
    imposte.ricevi_regole(c, {"anno": 2025, "versione": 1, "voci": [{"nome": "Salario", "per": "persona", "atteso": True}, {"nome": "Premi", "per": "famiglia", "atteso": True}]})
    f = {"fiscale": True, "anno_fiscale": 2025}
    metti(1, **f, voce_fiscale="Salario", persone=["Mario"]), metti(2, **f, voce_fiscale="Premi", persone=["Mario"])
    x = {v["nome"]: v["persone"] for v in imposte.dossier(c, 2025)["voci"]}
    assert x == {"Salario": {"Mario": 1, "Lina": 0}, "Premi": {"Mario": 1}}


def test_pagine_divise_per_persona(app, pl, dentro):
    c, arc = app.state.c, Archivio(app.state.c, pl)
    metti = lambda n, **k: arc.importa(scheda(n, testo=str(n), **k), pdf(str(n)))
    persone.imposta(c, RIGHE)
    metti(1, titolo="Fattura di Mario", persone=["Mario"], importo=100, fiscale=True, anno_fiscale=2025, voce_fiscale="X"), metti(2, titolo="Fattura di Ivo", persone=["Ivo"], importo=30, fiscale=False)
    metti(3, titolo="Fattura di tutti", persone=["Mario", "Ivo"], importo=7, fiscale=False)
    vede = lambda dove: {t for t in ("Mario", "Ivo", "tutti") if f"Fattura di {t}" in dentro.get(dove).text}
    assert vede("/documenti") == {"Mario", "Ivo", "tutti"} and vede("/documenti?persona=Ivo") == {"Ivo", "tutti"} and vede("/documenti?persona=comune") == {"tutti"}
    anno = c.execute("SELECT substr(data,1,4) FROM documento").fetchone()[0]
    assert vede(f"/costi?anno={anno}&persona=Ivo") == {"Ivo"} and vede(f"/costi?anno={anno}&persona=comune") == {"tutti"}
    assert re.findall(r'class="conta">([1-9]\d*)<', dentro.get("/documenti?persona=Ivo").text) == ["2"]
    assert vede("/imposte?anno=2025&persona=Ivo") == set() and vede("/imposte?anno=2025&persona=Mario") == {"Mario"}
    for dove in ("/", "/persone", "/scadenze?persona=Ivo", "/fissi?persona=Ivo", "/salute?persona=Ivo", "/documento/DOC-000003", "/documenti?persona=nessuno"):
        assert dentro.get(dove).status_code == 200, dove
    assert "/scadenze?persona=Ivo" in dentro.get("/costi?persona=Ivo").text
    k = re.search(r'name="csrf" value="([^"]+)', dentro.get("/persone").text)[1]
    dentro.post("/documento/DOC-000003/persone", data={"csrf": k, "nome": ["Lina Bianchi Prova"]})
    assert vede("/documenti?persona=Ivo") == {"Ivo"} and vede("/documenti?persona=Lina") == {"tutti"}
    dentro.post("/documento/DOC-000003/persone", data={"csrf": k})
    assert vede("/documenti?persona=comune") == {"tutti"}
    r = dentro.post("/impostazioni/persone", data={"csrf": k, "prima": "Mario Prova", "nome": "Mario Prova", "breve": "Papà"})
    assert r.status_code < 400 and [f["breve"] for f in persone.famiglia(c)] == ["Papà", "Lina", "Ivo"]


def test_assistenti_filtrano_per_persona(c, pl, metti):
    from portale import strumenti
    persone.imposta(c, RIGHE)
    metti(1, persone=["Mario"], importo=100), metti(2, persone=["Mario", "Ivo"], importo=7)
    usa = lambda nome, **a: strumenti.usa_locale(c, pl, nome, a)
    assert usa("cerca_documenti", persona="Ivo Prova")["trovati"] == 1 and usa("cerca_documenti", persona="mario")["trovati"] == 2
    anno = int(c.execute("SELECT substr(data,1,4) FROM documento").fetchone()[0])
    assert usa("statistiche_costi", anno=anno, persona="Mario")["valute"]["CHF"]["totale"] == 100
    with pytest.raises(ValueError, match="Persona non trovata"):
        usa("cerca_documenti", persona="Ugo")
