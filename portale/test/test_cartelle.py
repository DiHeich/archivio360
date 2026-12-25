import json

import pytest
from test_pc import sinc  # noqa: F401
from test_permessi import agente  # noqa: F401
from test_web import PC, app, csrf, dentro, fuori  # noqa: F401

from portale import archivio, permessi
from portale.archivio import AREE, BASE


@pytest.fixture(autouse=True)
def di_partenza():
    yield
    AREE.clear()
    AREE.update({a: list(cc) for a, cc in BASE.items()})


def elenco(**nuove):
    aree = {a: list(cc) for a, cc in BASE.items()} | nuove
    return {"schema": 1, "aree": [{"cartella": f"{n:02d} {a}", "nome": a, "categorie": [{"nome": k} for k in cc]} for n, (a, cc) in enumerate(aree.items(), 1)]}


def test_area_nuova_arriva_dal_pc_e_si_usa(sinc, dentro):  # noqa: F811
    sinc.metti(1)
    (sinc.a / "_metadati" / "cartelle.json").write_text(json.dumps(elenco(Barca=["Porto"])), "utf-8")
    (sinc.a / "13 Barca" / "Porto").mkdir(parents=True)
    assert sinc.giro()["nuovi"] == 1
    assert "Barca" in dentro.get("/documenti").text
    r = dentro.post("/documento/DOC-000001/sposta", data={"csrf": csrf(dentro), "collocazione": "Barca|Porto"}, follow_redirects=False)
    assert r.status_code == 303
    assert sinc.giro()["spostati"] == 1
    assert list((sinc.a / "13 Barca" / "Porto").rglob("*.pdf"))


def test_area_nuova_chiusa_agli_agenti_finche_non_accesa(c, agente):  # noqa: F811
    permessi.attiva(c, 1, list(BASE), "1 ora")
    archivio.ricevi_cartelle(c, elenco(Barca=["Porto"]))
    d = {"area": "Barca", "sensibile": 0, "tipo": "Fattura"}
    assert d["area"] not in permessi.accesso(c, agente).aree
    permessi.attiva(c, 1, ["Barca"], "1 ora")
    assert permessi.accesso(c, agente).aree == {"Barca"}


@pytest.mark.parametrize("rotto", [{}, {"aree": []}, {"aree": [{"nome": "Casa", "categorie": []}]}, elenco(**{"A|B": ["x"]}), elenco(**{"A": ["../x"]})])
def test_elenco_non_valido_non_cambia_niente(c, rotto):
    with pytest.raises(archivio.Rifiutato):
        archivio.ricevi_cartelle(c, rotto)
    assert AREE == BASE


def test_strumenti_con_le_aree_di_oggi():
    from assistente import STRUMENTI, strumenti
    assert "Barca" in json.dumps(strumenti(["Casa", "Barca"]))
    assert "Barca" not in json.dumps(STRUMENTI)


def test_documento_non_letto_si_vede_e_poi_si_completa(sinc, dentro, app):  # noqa: F811
    p = sinc.metti(1)
    f = sinc.a / "_metadati" / "DOC-000001.json"
    buona = json.loads(f.read_text("utf-8"))
    vuoti = ("mittente", "data", "scadenza", "importo", "valuta", "iban", "riferimento", "anno_riferimento", "fiscale", "anno_fiscale", "voce_fiscale", "motivo_fiscale", "regole_fiscali")
    muta = buona | dict.fromkeys(vuoti) | {"titolo": "Documento da leggere", "riassunto": "", "tipo": "Altro", "parole_chiave": [], "persone": [], "fiscale_da_confermare": True,
                                          "da_verificare": True, "motivi_verifica": ["il modello non è riuscito a leggere il documento"], "sensibile": True}
    f.write_text(json.dumps(muta), "utf-8")
    assert sinc.giro()["nuovi"] == 1 and p.exists()
    for via in ("/", "/documenti?solo=verificare", "/documento/DOC-000001", "/imposte?anno=2025", "/salute", "/costi", "/scadenze"):
        assert dentro.get(via).status_code == 200
    assert "Documento da leggere" in dentro.get("/documenti?solo=verificare").text and "non è riuscito a leggere" in dentro.get("/documento/DOC-000001").text
    assert "non è riuscito a leggerlo" in dentro.get("/imposte?anno=2025").text and "Documento da leggere" not in dentro.get("/salute").text
    f.write_text(json.dumps(buona | {"riassunto": "Letto", "parole_chiave": ["casa"], "da_verificare": False, "motivi_verifica": []}), "utf-8")
    assert sinc.giro()["aggiornati"] == 1
    d = app.state.c.execute("SELECT * FROM documento").fetchone()
    assert (d["titolo"], d["data"], d["riassunto"], d["da_verificare"]) == (buona["titolo"], buona["data"], "Letto", 0)
