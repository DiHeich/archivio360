import json

import pytest
from conftest import pdf, scheda
from test_pc import sinc  # noqa: F401
from test_web import PC, app, csrf, dentro, fuori, manda  # noqa: F401

from avvisi import giro
from avvisi import testo as messaggio
from portale import panoramica
from portale.archivio import sha


def doppio(cartella, nome="s1-2", di="DOC-000001", origine="x", contenuto="copia"):
    cartella.mkdir(parents=True, exist_ok=True)
    (cartella / f"{nome}.pdf").write_bytes(pdf(contenuto))
    (cartella / f"{nome}.json").write_text(json.dumps({"schema": 1, "file": f"{nome}.pdf", "doppione_di": di, "motivo": "Stesso testo", "titolo": "Bolletta bis", "data": "2025-02-14",
                                                      "mittente": "Azienda", "origine": {"file": "s1.pdf", "sha256": origine, "pagine": [2]}, "trovato_il": "2026-12-23T09:00:00+01:00"}), "utf-8")


def n_doc(t):
    return len(t.get("/api/pc/stato", headers=PC).json())


def test_doppione_certo_non_entra_e_si_vede(sinc, dentro):  # noqa: F811
    sinc.metti(1), doppio(sinc.lavoro / "doppioni")
    assert sinc.giro()["doppioni"] == 1 and "doppioni" not in sinc.giro() and n_doc(dentro) == 1
    p = dentro.get("/controllare").text
    assert "Bolletta bis" in p and "non aggiunti" in p and "È tutto in ordine" in p  # si sa, ma non è una cosa da decidere
    assert dentro.get("/controllare/gia/1").content == pdf("copia")
    dentro.post("/controllare/gia", data={"csrf": csrf(dentro), "fino": 1})
    assert "Bolletta bis" not in dentro.get("/controllare").text and dentro.get("/controllare/gia/1").status_code == 404
    sinc.giro()
    assert "Bolletta bis" not in dentro.get("/controllare").text


def test_doppione_ripreso_torna_in_ingresso(sinc, dentro, app):  # noqa: F811
    sinc.metti(1), doppio(sinc.lavoro / "doppioni")
    sinc.giro()
    dentro.post("/controllare/gia/1/diverso", data={"csrf": csrf(dentro)})
    sinc.giro(), sinc.giro()
    f = sinc.lavoro / "ingresso" / "NUOVO-s1-2.pdf"
    assert f.read_bytes() == pdf("copia") and not (sinc.lavoro / "doppioni" / "s1-2.pdf").exists()
    assert app.state.c.execute("SELECT stato, pdf FROM doppione").fetchone()[:] == ("ripreso", None)
    sinc.metti(2, origine={"file": f.name, "sha256": "q", "pagine": [1], "separazione": "unico"})
    sinc.giro()  # stessi dati di DOC-000001, ma il proprietario ha già detto che è un altro
    assert n_doc(dentro) == 2 and not app.state.c.execute(panoramica.DOPPI).fetchall()


def test_foto_identica(sinc, dentro):  # noqa: F811
    sinc.metti(1), doppio(sinc.lavoro / "doppioni")
    f = sinc.lavoro / "doppioni" / "s1-2.json"
    (f.parent / "foto.jpg").write_bytes(b"\xff\xd8\xfffoto")
    f.write_text(json.dumps(json.loads(f.read_text("utf-8")) | {"file": "foto.jpg"}), "utf-8")
    sinc.giro()
    assert dentro.get("/controllare/gia/1").headers["content-type"] == "image/jpeg"
    dentro.post("/controllare/gia/1/diverso", data={"csrf": csrf(dentro)})
    sinc.giro()
    assert (sinc.lavoro / "ingresso" / "NUOVO-foto.jpg").is_file()


def test_file_caricato_che_c_era_gia(sinc, dentro, pl, app):  # noqa: F811
    sinc.metti(1), sinc.giro()
    foto = b"\xff\xd8\xfffoto"
    pl.originale = lambda i: foto
    dentro.post("/aggiungi", data={"csrf": csrf(dentro)}, files=[("documenti", ("a.jpg", foto))])
    sinc.giro()
    next((sinc.lavoro / "ingresso").glob("ATT-*")).unlink()
    doppio(sinc.lavoro / "doppioni", origine=sha(foto))
    sinc.giro()
    d = app.state.c.execute("SELECT * FROM documento WHERE id LIKE 'ATT-%'").fetchone()
    assert d["stato"] == "cestino" and "già in archivio" in d["messaggio"] and not dentro.get("/api/pc/ingresso", headers=PC).json()


def test_stesso_file_due_volte_in_un_solo_invio(dentro, pl):  # noqa: F811
    dentro.post("/aggiungi", data={"csrf": csrf(dentro)}, files=[("documenti", (n, pdf("z"))) for n in ("a.pdf", "copia.pdf")])
    assert pl.caricati == 1 and "non l&#39;ho aggiunto di nuovo" in dentro.get("/documenti").text


@pytest.mark.parametrize("cambia,doppi", [({}, 1), ({"importo": 10}, 0), ({"data": "2025-03-14"}, 0), ({"riferimento": "B"}, 0), ({"tipo": "Richiamo"}, 0), ({"persone": ["Lina"]}, 0), ({"mittente": None}, 0),
                                          ({"data": "2025-03-14", "doppione_di": "DOC-000001"}, 1)])
def test_seconda_rete_del_portale(arc, c, cambia, doppi):
    arc.importa(scheda(1, "1", riferimento="A", persone=["Mario"]), pdf("1"))
    arc.importa(scheda(2, "2", **({"riferimento": None} | cambia)), pdf("2"))
    assert len(c.execute(panoramica.DOPPI).fetchall()) == doppi


@pytest.mark.parametrize("azione,stato,restano", [("stesso", "cestino", "[]"), ("diverso", "archiviato", "[]")])
def test_risposta_su_un_doppione_incerto(dentro, app, azione, stato, restano):  # noqa: F811
    manda(dentro, scheda(1), pdf())
    m = scheda(2, "b", titolo="Altra", da_verificare=True, motivi_verifica=["sembra uguale a DOC-000001"], doppione_di="DOC-000001")
    manda(dentro, m, pdf("b"))
    p = dentro.get("/controllare").text
    assert "È lo stesso documento?" in p and "Documenti da verificare" not in p and '<span class="quanti">1</span>' in p
    assert "Potrebbe essere un doppione" in dentro.get("/documento/DOC-000002").text
    assert dentro.post(f"/documento/DOC-000002/{azione}", data={"csrf": csrf(dentro)}).headers["location"] == "/controllare"
    d = app.state.c.execute("SELECT * FROM documento WHERE id='DOC-000002'").fetchone()
    assert d["stato"] == stato and "tutto in ordine" in dentro.get("/controllare").text
    manda(dentro, m | {"riassunto": "riletto"})  # la scheda ripete il dubbio: la risposta resta
    assert not app.state.c.execute(panoramica.DOPPI).fetchall()


def test_verificato_esce_dalla_cartella_99(sinc, dentro):  # noqa: F811
    p = sinc.metti(1, da_verificare=True, motivi_verifica=["importo dubbio"])
    f = sinc.a / "_metadati/DOC-000001.json"
    dove = sinc.a / "99 Da verificare" / p.name
    dove.parent.mkdir()
    p.rename(dove)
    f.write_text(json.dumps(json.loads(f.read_text("utf-8")) | {"percorso": f"99 Da verificare/{p.name}"}), "utf-8")
    (sinc.a / "02 Casa").mkdir(exist_ok=True)
    sinc.giro()
    assert "Importo dubbio" in dentro.get("/controllare").text
    dentro.post("/documento/DOC-000001/verificato", data={"csrf": csrf(dentro)})
    assert sinc.giro()["spostati"] == 1 and not dove.exists() and "02 Casa" in json.loads(f.read_text("utf-8"))["percorso"]


def test_scansioni_fallite(sinc, dentro):  # noqa: F811
    e = sinc.lavoro / "errori"
    e.mkdir(parents=True)
    (e / "lotto<1>.pdf".replace("<1>", "7")).write_bytes(b"x"), (e / "lotto7.txt").write_text("Fogli capovolti.", "utf-8"), (e / "ATT-1.pdf").write_bytes(b"x"), (e / "POSTA-9.pdf").write_bytes(b"x")
    assert sinc.giro()["fallite"] == 2
    p = dentro.get("/controllare").text
    assert "POSTA-9.pdf" in p and "allegato della posta" in p and "lotto7.pdf" in p and "Fogli capovolti." in p and "ATT-1" not in p
    dentro.post("/controllare/fallita", data={"csrf": csrf(dentro), "nome": "lotto7.pdf"})
    sinc.giro()
    assert "lotto7.pdf" not in dentro.get("/controllare").text and (e / "lotto7.pdf").exists()


def test_notifica_una_volta_sola_e_senza_contenuti(dentro, tmp_path):  # noqa: F811
    class H:
        get = staticmethod(lambda via: dentro.get(via, headers=PC))
    viste, memoria, ingresso = [], tmp_path / "a.json", tmp_path / "ingresso"
    fai = lambda: giro(H, memoria, ingresso, lambda *a: viste.append(a))
    manda(dentro, scheda(1, da_verificare=True, motivi_verifica=["x"]), pdf())
    ingresso.mkdir(), (ingresso / "lotto.pdf").write_bytes(b"x")
    assert not fai()  # le scansioni sono ancora in corso
    (ingresso / "lotto.pdf").unlink()
    assert fai() and not fai() and len(viste) == 1
    assert "Conguaglio" not in str(viste) and viste[0][0] == "Da controllare"


def test_testo_della_notifica():
    assert messaggio({}, {"chiavi": [], "gia": []}) is None
    assert messaggio({"chiavi": ["a", "b"]}, {"chiavi": ["a"], "gia": []}) is None
    assert messaggio({"chiavi": ["a"]}, {"chiavi": ["a", "b", "c"], "gia": ["z"]}) == ("Da controllare", "Ci sono 2 cose nuove da controllare, 3 in tutto. Un documento era già in archivio e non è stato aggiunto.")


def test_pagine_chiuse_a_chi_non_e_entrato(fuori):  # noqa: F811
    assert fuori.get("/controllare").headers["location"] == "/entra" and fuori.get("/controllare/gia/1").status_code == 303
    assert fuori.post("/controllare/gia", data={"fino": 1}).status_code in (303, 403) and fuori.get("/api/pc/avvisi").status_code == 401


def test_una_scansione_ferma_non_blocca_gli_avvisi(tmp_path):
    import os
    import time
    from types import SimpleNamespace as N
    http = N(get=lambda _: N(raise_for_status=lambda: None, json=lambda: {"chiavi": ["verifica:1"], "gia": []}))
    (tmp_path / "ingresso").mkdir()
    f, viste = tmp_path / "ingresso" / "ferma.pdf", []
    f.write_bytes(b"x")
    assert not giro(http, tmp_path / "a.json", tmp_path / "ingresso", lambda *a: viste.append(a)) and not viste
    os.utime(f, (time.time() - 4 * 3600,) * 2)
    assert giro(http, tmp_path / "a.json", tmp_path / "ingresso", lambda *a: viste.append(a)) and len(viste) == 1
