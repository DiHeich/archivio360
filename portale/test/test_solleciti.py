"""Un sollecito non conta due volte la stessa spesa, e si vede sempre se la sua fattura c'è."""
import re

import pytest
from conftest import pdf, scheda
from test_web import app, dentro, fuori  # noqa: F401

from portale import acquisti, costi, panoramica, solleciti
from portale.archivio import Archivio


@pytest.fixture
def c(app):  # noqa: F811
    return app.state.c


@pytest.fixture
def doc(c, pl):
    a = Archivio(c, pl)

    def f(n, tipo="Fattura", importo=80, data="2026-03-01", **k):
        a.importa(scheda(n, testo=str(n), tipo=tipo, importo=importo, data=data, **{"mittente": "Ditta Prova SA", "scadenza": None, "titolo": f"{tipo} {n}", "riassunto": "", "valuta": "CHF"} | k), pdf(str(n)))
    return f


@pytest.fixture
def fai(c, dentro):  # noqa: F811
    k = re.search(r'name="csrf" value="([^"]+)', dentro.get("/").text)[1]
    return lambda n, azione, **d: dentro.post(f"/documento/DOC-00000{n}/{azione}", data={"csrf": k} | d)


riga = lambda c, n: c.execute("SELECT * FROM documento WHERE id=?", (f"DOC-00000{n}",)).fetchone()
totale = lambda c: costi.totali(acquisti.spese(c), 2026).get("CHF", {"totale": 0})["totale"]


def test_fattura_in_archivio(c, dentro, doc):  # noqa: F811
    doc(2, "Richiamo", data="2026-04-01")
    assert costi.conta(riga(c, 2)) == "da_confermare" and "manca la fattura" in dentro.get("/documenti").text
    doc(1)  # la fattura arriva dopo
    assert riga(c, 2)["fattura"] == "DOC-000001" and costi.conta(riga(c, 2)) == "no" and totale(c) == 8000
    assert not any(k for k, *_, dove in panoramica.da_controllare(c) if "costi" in dove)
    t = dentro.get("/documento/DOC-000002").text
    assert "La fattura c'è ed è già contata" in t.replace("&#39;", "'") and 'href="/documento/DOC-000001"' in t and "Hai pagato" not in t
    assert "già contata" in dentro.get("/documenti").text and "Il suo sollecito" in dentro.get("/documento/DOC-000001").text
    costi.scegli(c, "DOC-000001", "no")
    assert "non è contata" in dentro.get("/documenti").text


def test_fattura_nel_cestino(c, pl, doc):
    doc(1), doc(2, "Richiamo", data="2026-04-01")
    c.execute("UPDATE documento SET stato='cestino' WHERE id='DOC-000001'")
    solleciti.collega(c)
    assert riga(c, 2)["fattura"] is None and costi.conta(riga(c, 2)) == "da_confermare"


def test_numero_uguale_e_spese(c, dentro, doc, fai):  # noqa: F811
    doc(1, riassunto="Fattura 900100200 per un ombrellone.")
    doc(2, "Richiamo", 95, "2026-04-01", riassunto="Secondo sollecito per la fattura 900100200 del 01.03.2026.")
    assert riga(c, 2)["fattura"] == "DOC-000001" and totale(c) == 8000
    fai(1, "pagato", quando="2026-03-20")
    assert not riga(c, 2)["pagato_si"] and totale(c) == 8000 and not panoramica.da_pagare(c, riga(c, 2))
    fai(2, "pagato", quando="2026-04-10")
    assert totale(c) == 9500 and "15.00 di spese" in dentro.get("/documento/DOC-000002").text
    fai(2, "costo", scelta="si")
    assert totale(c) == 17500 and "Contati due volte" in dentro.get("/costi?anno=2026").text  # la scelta a mano resta, ma si vede
    fai(2, "costo", scelta="no")
    assert totale(c) == 8000


def test_non_sicura_si_chiede(c, dentro, doc, fai):  # noqa: F811
    doc(1, titolo="Tappeto"), doc(2, "Richiamo", 95, "2026-04-01")
    assert riga(c, 2)["fattura_forse"] == "DOC-000001"
    for dove in ("/costi?anno=2026", "/documento/DOC-000002"):
        t = dentro.get(dove).text
        assert "È il sollecito di questa fattura?" in t and "Tappeto" in t
    fai(2, "sollecito", scelta="stessa")
    assert riga(c, 2)["fattura"] == "DOC-000001" and costi.conta(riga(c, 2)) == "no"
    doc(3, "Richiamo", 90, "2026-04-02")
    fai(3, "sollecito", scelta="altra")
    doc(4, mittente="Altri", data="2026-01-01")  # un nuovo documento non riapre la domanda
    assert riga(c, 3)["fattura_forse"] is None and "Hai pagato" in dentro.get("/documento/DOC-000003").text


def test_numeri_diversi_si_chiede(c, doc):
    doc(1, riassunto="Fattura 111111 di marzo."), doc(2, "Richiamo", data="2026-04-01", riassunto="Sollecito per la fattura 222222.")
    assert riga(c, 2)["fattura"] is None and riga(c, 2)["fattura_forse"] == "DOC-000001"


def test_solo_il_sollecito(c, dentro, doc, fai):  # noqa: F811
    doc(1, "Richiamo", 82)
    t = dentro.get("/costi?anno=2026").text
    assert "Hai pagato CHF" in t and "82.00" in t and "è segnato come pagato" in t
    fai(1, "sollecito", scelta="pagato")
    d = riga(c, 1)
    assert d["pagato_si"] and d["pagato"] is None and totale(c) == 8200
    doc(2, "Richiamo", 50, mittente="Seconda Ditta")
    fai(2, "sollecito", scelta="no")
    assert totale(c) == 8200 and not riga(c, 2)["pagato_si"]


def test_solo_il_sollecito_ma_pagato(c, doc):
    doc(1, "Richiamo", 82, pagato=True)
    assert totale(c) == 8200


def test_due_solleciti_senza_fattura(c, dentro, doc, fai):  # noqa: F811
    doc(1, "Richiamo", 82), doc(2, "Richiamo", 82, "2026-04-01")
    assert costi.conta(riga(c, 2)) == "no" and "Ripete un altro sollecito" in dentro.get("/documenti").text
    fai(1, "sollecito", scelta="pagato")
    assert totale(c) == 8200


def test_si_vede_anche_tra_le_scadenze_e_da_controllare(c, dentro, doc):  # noqa: F811
    from datetime import date, timedelta
    doc(1, "Richiamo", 82, data=str(date.today()), scadenza=str(date.today() + timedelta(5)), da_verificare=True, motivi_verifica=["Data incerta"])
    for dove in ("/scadenze", "/controllare", "/documenti"):
        assert "C'è solo il sollecito" in dentro.get(dove).text, dove


def test_un_archivio_di_prima_si_aggiorna_all_avvio(tmp_path, pl):
    """Le colonne nuove arrivano prima di qualunque lettura che le usa."""
    from fastapi.testclient import TestClient
    from portale import db, web
    p = tmp_path / "vecchio.db"
    v = db.prepara(p)
    for col in ("fattura", "fattura_forse", "fattura_mano", "spese_cent", "pagato_cent", "divisa", "paga_nome"):
        v.execute(f"ALTER TABLE documento DROP COLUMN {col}")
    v.close()
    with TestClient(web.crea("s" * 40, "k" * 40, pl, sottofondo=False, percorso_db=p)) as h:
        assert h.get("/stato").status_code < 500
    assert "spese_cent" in {r["name"] for r in db.apri(p).execute("PRAGMA table_info(documento)")}


def test_contato_prima_di_sapere_della_fattura(c, dentro, doc, fai):  # noqa: F811
    doc(1), doc(2, "Richiamo", 95, "2026-04-01")
    fai(2, "costo", scelta="si")
    assert totale(c) == 17500 and "È il sollecito di questa fattura?" in dentro.get("/documento/DOC-000002").text
    fai(2, "sollecito", scelta="stessa")
    assert totale(c) == 8000


def test_pagata_un_altra_cifra(c, dentro, doc, fai):  # noqa: F811
    doc(1, "Richiamo", 82)
    assert "Ho pagato un'altra cifra" in dentro.get("/documento/DOC-000001").text
    fai(1, "sollecito", scelta="cifra")
    assert costi.conta(riga(c, 1)) == "da_confermare"  # senza la cifra non si salva niente
    fai(1, "sollecito", scelta="cifra", cifra="60,50", quando="2026-04-02")
    assert totale(c) == 6050 and riga(c, 1)["pagato"] == "2026-04-02" and "60.50" in dentro.get("/documento/DOC-000001").text
    fai(1, "pagato", scelta="no")
    assert costi.conta(riga(c, 1)) == "da_confermare" and riga(c, 1)["pagato_cent"] is None


def test_un_documento_arriva_a_meta_del_conto(c, doc, monkeypatch):
    """Due invii insieme: mentre uno ricalcola i collegamenti, l'altro salva una fattura. Il secondo aspetta, e nessuno dei due fallisce."""
    import sqlite3
    doc(2, "Richiamo", data="2026-04-01")
    dove = c.execute("PRAGMA database_list").fetchone()["file"]
    assert dove
    altro, vera, esiti = sqlite3.connect(dove, timeout=0, isolation_level=None), solleciti.cerca, []

    def cerca(k, d):
        try:  # l'altro invio, proprio tra la lettura dell'elenco e la ricerca della fattura
            campi = [r[1] for r in altro.execute("PRAGMA table_info(documento)")]
            scelti = ",".join({"id": "'DOC-000009'", "tipo": "'Fattura'", "paperless_id": "9999", "data": "'2026-03-01'"}.get(x, x) for x in campi)
            altro.execute(f"INSERT INTO documento({','.join(campi)}) SELECT {scelti} FROM documento WHERE id='DOC-000002'")
            esiti.append("entrato")
        except sqlite3.OperationalError as e:
            esiti.append(str(e))
        return vera(k, d)

    monkeypatch.setattr(solleciti, "cerca", cerca)
    solleciti.collega(c)
    assert esiti == ["database is locked"]
    monkeypatch.undo()
    doc(1)
    assert riga(c, 2)["fattura"] == "DOC-000001" and not c.in_transaction


def test_un_errore_nei_collegamenti_non_lascia_la_scheda_a_meta(c, doc, monkeypatch):
    def rotto(_):
        raise KeyError("DOC-000009")
    monkeypatch.setattr(solleciti, "collega", rotto)
    with pytest.raises(KeyError):
        doc(1)
    assert riga(c, 1) is None
    monkeypatch.undo()
    doc(1)
    assert riga(c, 1)


def test_sollecito_al_posto_di_una_fattura_annullata(c, doc):
    """Un'altra fattura della stessa ditta con un importo vicino non c'entra: il sollecito è l'unica traccia della spesa."""
    doc(1, importo=70, data="2026-03-01")
    doc(2, "Altro", importo=None, data="2026-03-02")
    doc(3, "Richiamo", importo=75, data="2026-04-01", pagato=True, riassunto="Primo richiamo. Sostituisce DOC-000002, annullato: il costo conta qui.")
    assert not riga(c, 3)["fattura"] and not riga(c, 3)["fattura_forse"] and costi.conta(riga(c, 3)) == "si" and totale(c) == 14500
    doc(4, "Richiamo", importo=75, data="2026-04-01", pagato=True, riassunto="Sostituisce DOC-000001.")  # quella fattura però conta ancora: si chiede
    assert riga(c, 4)["fattura_forse"] == "DOC-000001" and totale(c) == 14500
