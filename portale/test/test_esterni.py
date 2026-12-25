"""Costi di chi non è in famiglia: da soli non contano, divisi con la famiglia conta solo la propria parte."""
import json
import re
from datetime import date

import pytest
from conftest import pdf, scheda
from test_web import app, dentro, fuori  # noqa: F401

from portale import costi, fissi, imposte, panoramica, persone
from portale.archivio import Archivio, Rifiutato

ANNO = date.today().year


@pytest.fixture
def c(app, pl):  # noqa: F811
    c = app.state.c
    persone.imposta(c, [{"nome": "Mario Prova"}, {"nome": "Lina Bianchi Prova"}])
    persone.ricevi_animali(c, {"animali": [{"nome": "Fido", "specie": "cane"}]})
    a = Archivio(c, pl)
    a.importa(scheda(1, testo="1", data=f"{ANNO}-01-05", importo=100, persone=["Mario Prova"], sensibile=True), pdf("1"))
    a.importa(scheda(2, testo="2", data=f"{ANNO}-01-06", importo=30, mittente="Altra Ditta", area="Altre persone", categoria="Anna Esterna", persone=["Esterna Anna"]), pdf("2"))
    return c


@pytest.fixture
def fai(c, dentro):  # noqa: F811
    k = re.search(r'name="csrf" value="([^"]+)', dentro.get("/").text)[1]
    return lambda dove, **d: dentro.post(dove, data={"csrf": k} | d)


D = "/documento/DOC-000001"
doc = lambda c, n=1: c.execute("SELECT * FROM documento WHERE id=?", (f"DOC-00000{n}",)).fetchone()
totale = lambda c: (panoramica.soldi(c) or {"totale": 0})["totale"]


def test_solo_di_fuori_non_conta(c, dentro, fai):  # noqa: F811
    assert totale(c) == 10000 and "Altre persone" in dentro.get(D).text and "Esterna Anna" in dentro.get(D).text
    fai(D + "/persone", nome=["Esterna Anna"])
    d = doc(c)
    assert json.loads(d["persone"]) == ["Esterna Anna"] and totale(c) == 0
    assert d["area"] == "Casa" and d["sensibile"] == 1 and not c.execute("SELECT 1 FROM richiesta").fetchone()  # né spostato né senza protezione
    assert "non conta nelle spese" in dentro.get(D).text.lower()
    t = dentro.get("/costi", params={"persona": "Esterna Anna"}).text
    assert "130.00" in t and "Tutte" in t and 'aria-current="page">Esterna Anna' in t
    assert "Conguaglio" in dentro.get("/documenti", params={"persona": "Esterna Anna"}).text
    assert "130.00" in dentro.get("/costi?persona=altri").text
    assert fissi.da_leggere(c)["documenti"] == []


def test_diviso_chiede_la_parte(c, dentro, fai, pl):  # noqa: F811
    fai(D + "/persone", nome=["Mario Prova", "Esterna Anna"])
    assert costi.senza_parte(doc(c)) and totale(c) == 0
    t = dentro.get(D).text
    assert "È divisa con chi non è in famiglia" in t and "Da scrivere" in t and "Manca la tua parte" in dentro.get("/costi").text
    fai(D + "/quota", parte="40")
    assert totale(c) == 4000
    Archivio(c, pl).importa(scheda(1, testo="1", data=f"{ANNO}-01-05", importo=100, persone=["Lina Bianchi Prova"], quota=70, titolo="Riletto"), None)
    assert totale(c) == 4000 and json.loads(doc(c)["persone"]) == ["Mario Prova", "Esterna Anna"]  # la scelta resta
    fai(D + "/persone", nome=["Mario Prova"])
    assert not doc(c)["divisa"]


def test_diviso_con_un_animale(c, fai):
    fai(D + "/persone", nome=["Esterna Anna"], animale=["Fido"])
    assert costi.senza_parte(doc(c))


def test_nome_nuovo_o_gia_noto(c, fai):
    fai(D + "/persone", nuovo="  anna ")
    assert json.loads(doc(c)["persone"]) == ["Esterna Anna"]
    fai(D + "/persone", nuovo="Zeno Lontano")
    assert json.loads(doc(c)["persone"]) == ["Zeno Lontano"] and [e["nome"] for e in persone.esterni(c)] == ["Esterna Anna", "Zeno Lontano"]
    fai(D + "/persone", nuovo="Mario")
    assert json.loads(doc(c)["persone"]) == ["Mario Prova"] and totale(c) == 10000


def test_anche_da_altre_persone_a_casa(c, fai):
    fai("/documento/DOC-000002/persone", nome=["Mario Prova"])
    assert doc(c, 2)["area"] == "Altre persone" and totale(c) == 13000


def test_imposte(c, fai):
    from test_imposte_panoramica import REGOLE
    imposte.ricevi_regole(c, REGOLE | {"anno": ANNO})
    voce = imposte.regole(c, ANNO)["voci"][0]["nome"]
    quanti = lambda: imposte.dossier(c, ANNO)["quanti"]
    imposte.scegli(c, "DOC-000001", True, ANNO, voce)
    assert quanti() == 1
    fai(D + "/persone", nome=["Esterna Anna"])
    assert quanti() == 0
    fai(D + "/persone", nome=["Mario Prova"])
    assert quanti() == 1  # la scelta di prima torna
    fai(D + "/persone", nome=["Esterna Anna"])
    imposte.scegli(c, "DOC-000001", True, ANNO, voce)
    assert quanti() == 1  # scelto dopo: vale


def test_chi_paga_la_fattura(c, dentro, fai):  # noqa: F811
    fai(D + "/quota", altro="si", parte="20", chi_paga="anna")
    assert doc(c)["paga_nome"] == "Esterna Anna" and json.loads(doc(c)["persone"]) == ["Mario Prova"]
    assert "La fattura la paga Esterna Anna" in dentro.get(D).text
    fai(D + "/quota", parte="20", chi_paga="anna")
    assert doc(c)["paga_nome"] == ""


def test_impostazioni(c, dentro, fai, pl):  # noqa: F811
    assert 'id="esterni"' in dentro.get("/impostazioni").text
    fai("/impostazioni/esterni", nome="Zeno Lontano")
    fai("/impostazioni/esterni", prima="Esterna Anna", nome="Anna Verdi")
    assert json.loads(doc(c, 2)["persone"]) == ["Anna Verdi"]
    Archivio(c, pl).importa(scheda(2, testo="2", data=f"{ANNO}-01-06", importo=30, mittente="Altra Ditta", area="Altre persone", categoria="Anna Esterna", persone=["Anna Esterna"], titolo="Riletto"), None)
    assert json.loads(doc(c, 2)["persone"]) == ["Anna Verdi"]  # il vecchio nome sulla scheda diventa quello nuovo
    fai("/impostazioni/esterni/archivia", nome="Zeno Lontano")
    dentro.get("/")  # qui si legge l'avviso
    assert "Zeno" not in dentro.get(D).text
    fai("/impostazioni/esterni/elimina", nome="Zeno Lontano")
    assert [e["nome"] for e in persone.esterni(c)] == ["Anna Verdi"]
    fai("/impostazioni/esterni/archivia", nome="Anna Verdi")
    with pytest.raises(Rifiutato):
        persone.elimina(c, "esterni", "Anna Verdi")
    for male in ("Mario Prova", "", "…"):
        with pytest.raises(Rifiutato):
            persone.salva_esterno(c, "", male)
    assert dentro.get("/impostazioni").status_code == 200


def test_chi_era_fuori_entra_in_famiglia(c, fai):
    fai(D + "/persone", nome=["Mario Prova", "Esterna Anna"])
    persone.salva_persona(c, "", "Anna Esterna", "", False)
    assert not doc(c)["divisa"] and persone.esterni(c) == [] and totale(c) == 10000
