"""Animali, data di pagamento scritta a mano, documenti di chi non è in famiglia."""
import json
import re
from datetime import date, timedelta

import pytest

from conftest import pdf, scheda
from portale import costi, db, imposte, panoramica, persone, strumenti
from portale.archivio import Archivio, Rifiutato
from test_web import PC, app, dentro, fuori  # noqa: F401

FAMIGLIA = [{"nome": "Mario Prova"}, {"nome": "Zeno Prova", "figlio": "si"}]
CASA = {"animali": [{"nome": "Fido", "specie": "cane", "razza": "beagle", "sesso": "maschio", "riconosci": ["Fido"]}, {"nome": "Birba", "specie": "cane", "razza": None, "sesso": "femmina"},
                    {"nome": "Zeno", "specie": "gatto", "sesso": "maschio"}]}
VET = {"area": "Animali", "categoria": "Veterinario", "tipo": "Fattura", "persone": []}


@pytest.fixture
def pieno(app, pl):
    c = app.state.c
    persone.imposta(c, FAMIGLIA), persone.ricevi_animali(c, CASA)
    a = Archivio(c, pl)
    return lambda n, **k: a.importa(scheda(n, testo=str(n), **k), pdf(str(n)))


def test_ogni_animale_ha_i_suoi_documenti_e_le_spese_si_contano_una_volta(app, dentro, pieno):
    c = app.state.c
    pieno(1, titolo="Visita di Fido", animali=["Fido"], importo=100, **VET), pieno(2, titolo="Vaccino dei cani", animali=["Fido", "Birba"], importo=40, **VET)
    pieno(3, titolo="Crocchette", importo=7, **VET | {"categoria": "Cibo e accessori"}), pieno(4, titolo="Visita di Zeno gatto", animali=["Zeno"], importo=30, **VET)
    pieno(5, titolo="Pediatra di Zeno", persone=["Zeno Prova"], importo=500)
    vede = lambda dove: {t for t in ("Visita di Fido", "Vaccino dei cani", "Crocchette", "Visita di Zeno gatto", "Pediatra di Zeno") if t in dentro.get(dove).text}
    assert vede("/animali") == {"Visita di Fido", "Vaccino dei cani", "Crocchette", "Visita di Zeno gatto"}
    assert vede("/animali?animale=Fido") == vede("/documenti?animale=Fido") == {"Visita di Fido", "Vaccino dei cani"}
    assert vede("/animali?animale=Zeno") == {"Visita di Zeno gatto"} and vede("/documenti?persona=Zeno") == {"Pediatra di Zeno"}  # il gatto non è il figlio
    t = dentro.get("/animali").text
    assert re.findall(r"<strong>([\d'.]+ CHF|CHF [\d'.]+)</strong>", t) == ["CHF 100.00", "CHF 0.00", "CHF 30.00", "CHF 47.00"] and "CHF 177.00" in t
    assert {k: sum(d["importo_cent"] for d in costi.righe(c, lambda d: persone.solo(persone.di(d), k, persone.famiglia(c)))) for k in ("Zeno", "comune", "animali")} == {"Zeno": 50000, "comune": 0, "animali": 17700}
    s = strumenti.SessioneLocale(c, None, "prova")
    anno = int(scheda(1)["data"][:4])
    assert strumenti.cerca(s, persona="fido")["trovati"] == 2 and strumenti.statistiche(s, anno, persona="Fido")["valute"]["CHF"]["totale"] == 100
    assert strumenti.statistiche(s, anno, persona="animali")["valute"]["CHF"]["totale"] == 177 and strumenti.statistiche(s, anno)["valute"]["CHF"]["totale"] == 677


def test_stesso_veterinario_due_animali_non_e_un_doppione(app, pieno):
    c = app.state.c
    for n, chi in ((1, "Fido"), (2, "Birba")):
        pieno(n, titolo="Vaccino", animali=[chi], importo=40, **VET)
    assert not costi.doppioni(costi.righe(c)) and not c.execute("SELECT 1 FROM documento WHERE doppione_di IS NOT NULL").fetchone()


def test_correggo_l_animale_e_resta(app, dentro, pieno, pl):
    c = app.state.c
    pieno(1, animali=["Fido"], **VET)
    k = re.search(r'name="csrf" value="([^"]+)', dentro.get("/documento/DOC-000001").text)[1]
    dentro.post("/documento/DOC-000001/persone", data={"csrf": k, "animale": ["Birba", "Sconosciuto"]})
    Archivio(c, pl).importa(scheda(1, testo="1", animali=["Fido"], motivi_verifica=["altro"], **VET), None)
    assert json.loads(c.execute("SELECT animali FROM documento").fetchone()[0]) == ["Birba"]


def test_data_di_pagamento_dalla_scheda(app, dentro, pieno, pl):
    c, a = app.state.c, Archivio(app.state.c, pl)
    dopo = (date.today() + timedelta(days=5)).isoformat()
    f = {"tipo": "Fattura", "scadenza": dopo}
    pieno(1, pagato=True, pagato_il="2026-07-08", **f), pieno(2, pagato=True, pagato_il=None, **f), pieno(3, pagato=None, pagato_il=None, **f), pieno(4, **f), pieno(5, pagato_il=dopo, pagato=True, **f)
    leggi = lambda: [tuple(r) for r in c.execute("SELECT pagato, pagato_si FROM documento ORDER BY id")]
    assert leggi() == [("2026-07-08", 1), (None, 1), (None, 0), (None, 0), (None, 1)]
    assert {x["documento"] for x in panoramica.agenda(c)} == {"DOC-000003", "DOC-000004"}
    assert len(strumenti.fatture_da_pagare(strumenti.SessioneLocale(c, None, "prova"))["fatture"]) == 2
    assert "Pagata, senza data" in dentro.get("/documento/DOC-000002").text and "Pagata il" in dentro.get("/documento/DOC-000001").text
    k = re.search(r'name="csrf" value="([^"]+)', dentro.get("/documento/DOC-000003").text)[1]
    dentro.post("/documento/DOC-000003/pagato", data={"csrf": k, "scelta": "senza"}), dentro.post("/documento/DOC-000001/pagato", data={"csrf": k, "scelta": "no"})
    a.importa(scheda(1, testo="1", pagato=True, pagato_il="2026-07-08", motivi_verifica=["altro"], **f), None)  # la scelta del proprietario vince
    a.importa(scheda(2, testo="2", pagato=None, pagato_il=None, motivi_verifica=["altro"], **f), None)  # la lettura corretta riapre la fattura
    assert leggi()[:3] == [(None, 0), (None, 0), (None, 1)]


def test_pagata_senza_data_non_indovina_l_anno_fiscale(app, pieno):
    c = app.state.c
    imposte.ricevi_regole(c, {"anno": 2025, "versione": 1, "voci": [{"nome": "Spese mediche", "conta_il_pagamento": True}]})
    pieno(1, tipo="Fattura", fiscale=True, anno_fiscale=2025, voce_fiscale="Spese mediche", pagato=True), pieno(2, tipo="Fattura", fiscale=True, anno_fiscale=2025, voce_fiscale="Spese mediche", pagato_il="2026-01-10")
    assert {d["id"]: d["perche"][:20] for d in imposte.dossier(c, 2025)["valutare"]} == {"DOC-000001": "Risulta pagata, ma m", "DOC-000002": "Risulta pagata nel 2"}


def test_chi_non_e_in_famiglia_resta_fuori_dai_conti(app, dentro, pieno, pl):
    c, f = app.state.c, {"fiscale": True, "anno_fiscale": 2025, "voce_fiscale": "X"}
    altra = {"area": "Altre persone", "categoria": "Anna Esterna", "persone": ["Anna Esterna"]}
    pieno(1, titolo="Mia fattura", persone=["Mario Prova"], importo=100, tipo="Fattura", **f), pieno(2, titolo="Fattura di Anna", importo=900, tipo="Fattura", **f, **altra)
    anno = scheda(1)["data"][:4]
    t = dentro.get(f"/costi?anno={anno}").text
    assert "Fattura di Anna" not in t and "Un documento di <a" in t and "Fattura di Anna" in dentro.get(f"/costi?anno={anno}&persona=altri").text
    assert [d["quanti"] for d in (imposte.dossier(c, 2025), imposte.dossier(c, 2025, altri=True))] == [1, 2] and imposte.dossier(c, 2025)["di_altri"] == 1
    assert panoramica.soldi(c, date(int(anno), 12, 31))["totale"] == 10000
    assert "Fattura di Anna" in dentro.get("/documenti?persona=altri").text and "Mia fattura" not in dentro.get("/documenti?persona=altri").text
    imposte.scegli(c, "DOC-000002", True, 2025)  # se il proprietario lo segna a mano, vale la sua scelta
    assert imposte.dossier(c, 2025)["quanti"] == 2


def test_un_referto_di_altri_resta_protetto_se_lo_sposto(app, pieno, pl):
    c, a = app.state.c, Archivio(app.state.c, pl)
    from portale import archivio
    archivio.ricevi_cartelle(c, {"aree": [{"nome": "Salute", "categorie": [{"nome": "Referti e visite"}]}, {"nome": "Altre persone", "categorie": [{"nome": "Anna Esterna"}]}, {"nome": "Casa", "categorie": [{"nome": "Affitto"}]}]})
    pieno(1, area="Salute", categoria="Referti e visite", sensibile=True, persone=["Anna Esterna"])
    try:
        a.sposta("DOC-000001", "Altre persone", "Anna Esterna")
        assert archivio.medico(a.prendi("DOC-000001"))
        a.sposta("DOC-000001", "Casa", "Affitto")
        assert archivio.medico(a.prendi("DOC-000001"))
    finally:
        archivio.AREE.clear(), archivio.AREE.update({x: list(y) for x, y in archivio.BASE.items()})


def test_elenco_animali_dal_pc(app, fuori):
    assert fuori.post("/api/pc/animali", json=CASA).status_code in (401, 403)
    assert fuori.post("/api/pc/animali", json=CASA, headers=PC).status_code == 200 and [a["nome"] for a in persone.animali(app.state.c)] == ["Fido", "Birba", "Zeno"]
    assert fuori.post("/api/pc/animali", json={"animali": [{"specie": "cane"}]}, headers=PC).status_code == 422 and len(persone.animali(app.state.c)) == 3
